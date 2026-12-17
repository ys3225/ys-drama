"""分镜 API：查询某集分镜、单条编辑、删除。

分镜由 storyboard_breaker Agent 生成（见 api/v1/agent.py 的 break-storyboards），
这里负责把它读出来给人看、允许人工微调，以及给前端生视频按钮提供数据。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text, update

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import (
    Character,
    CharacterStyling,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.base import utcnow
from app.models.drama import Drama, Episode, EpisodeSnapshot
from app.models.task import Asset, SysTask
from app.services.continuity import review_episode
from app.services.storyboard_versions import archived_ids, restore_storyboards

router = APIRouter(prefix="/storyboards", tags=["storyboards"])


class ShotBindings(BaseModel):
    script_scene: int | None = Field(default=None, ge=0, le=99999)
    scene_id: int | None = None
    character_ids: list[int] | None = None
    prop_ids: list[int] | None = None
    image_prompt: str | None = Field(default=None, max_length=4000)
    result: str | None = None


class StoryboardCreate(ShotBindings):
    """无需调用文本模型，手工追加一条分镜。"""

    episode_id: int
    title: str = Field(default="", max_length=200)
    description: str = ""
    video_prompt: str = Field(min_length=1, max_length=3500)
    duration: int = Field(default=5, ge=1, le=60)


class StoryboardUpdate(ShotBindings):
    """可人工编辑的字段，全部可选；只更新传入的字段。"""

    title: str | None = None
    location: str | None = None
    time: str | None = None
    shot_type: str | None = None
    angle: str | None = None
    movement: str | None = None
    description: str | None = None
    atmosphere: str | None = None
    video_prompt: str | None = None
    bgm_prompt: str | None = None
    sound_effect: str | None = None
    duration: int | None = Field(default=None, ge=1, le=60)


async def _serialize(session: SessionDep, boards: list[Storyboard]) -> list[dict[str, object]]:
    """把分镜连同角色、道具、场景名一起序列化。"""
    if not boards:
        return []
    ids = [b.id for b in boards]

    links = list(
        (
            await session.execute(
                select(StoryboardCharacter).where(StoryboardCharacter.storyboard_id.in_(ids))
            )
        )
        .scalars()
        .all()
    )
    prop_links = list(
        (await session.execute(select(StoryboardProp).where(StoryboardProp.storyboard_id.in_(ids))))
        .scalars()
        .all()
    )
    char_ids = {link.character_id for link in links}
    props_ids = {link.prop_id for link in prop_links}
    scenes_ids = {b.scene_id for b in boards if b.scene_id}
    styling_ids = {link.styling_id for link in links if link.styling_id}

    chars = (
        (await session.execute(select(Character).where(Character.id.in_(char_ids)))).scalars().all()
        if char_ids
        else []
    )
    stylings = (
        (
            await session.execute(
                select(CharacterStyling).where(CharacterStyling.id.in_(styling_ids))
            )
        )
        .scalars()
        .all()
        if styling_ids
        else []
    )
    props = (
        ((await session.execute(select(Prop).where(Prop.id.in_(props_ids)))).scalars().all())
        if props_ids
        else []
    )
    scenes = (
        ((await session.execute(select(Scene).where(Scene.id.in_(scenes_ids)))).scalars().all())
        if scenes_ids
        else []
    )
    char_by_id = {c.id: c.name for c in chars}
    styling_by_id = {s.id: s.name for s in stylings}
    prop_by_id = {p.id: p.name for p in props}
    scene_by_id = {s.id: s.location for s in scenes}

    links_by_board: dict[int, list[dict[str, object]]] = {}
    for link in links:
        links_by_board.setdefault(link.storyboard_id, []).append(
            {
                "character_id": link.character_id,
                "name": char_by_id.get(link.character_id),
                "styling_id": link.styling_id,
                "styling_name": styling_by_id.get(link.styling_id) if link.styling_id else None,
            }
        )
    props_by_board: dict[int, list[dict[str, object]]] = {}
    for link in prop_links:
        props_by_board.setdefault(link.storyboard_id, []).append(
            {"prop_id": link.prop_id, "name": prop_by_id.get(link.prop_id)}
        )

    # 只回传视频使用的首帧和实测时长，不暴露完整任务参数。
    sources = {
        (asset.storyboard_id, asset.url): (
            (params or {}).get("first_frame_asset_id"),
            (asset.details or {}).get("duration_seconds"),
            (asset.details or {}).get("provider") == "mock"
            or bool((asset.details or {}).get("placeholder")),
        )
        for asset, params in await session.execute(
            select(Asset, SysTask.params)
            .outerjoin(SysTask, SysTask.id == Asset.video_gen_id)
            .where(
                Asset.storyboard_id.in_(ids), Asset.type == "video", Asset.deleted_at.is_(None),
                Asset.url.in_([b.video_url for b in boards if b.video_url]),
            )
        )
    }
    return [
        {
            "id": b.id,
            "episode_id": b.episode_id,
            "storyboard_number": b.storyboard_number,
            "script_scene": b.script_scene,
            "title": b.title,
            "location": b.location,
            "time": b.time,
            "shot_type": b.shot_type,
            "angle": b.angle,
            "movement": b.movement,
            "description": b.description,
            "result": b.result,
            "atmosphere": b.atmosphere,
            "image_prompt": b.image_prompt,
            "video_prompt": b.video_prompt,
            "bgm_prompt": b.bgm_prompt,
            "sound_effect": b.sound_effect,
            "duration": b.duration,
            "scene_id": b.scene_id,
            "scene_name": scene_by_id.get(b.scene_id) if b.scene_id else None,
            "status": b.status,
            "video_url": b.video_url,
            "used_frame_id": sources.get((b.id, b.video_url), (None, None))[0],
            "source_seconds": sources.get((b.id, b.video_url), (None, None))[1],
            "is_test": sources.get((b.id, b.video_url), (None, None, False))[2],
            "composed_image": b.composed_image,
            "characters": links_by_board.get(b.id, []),
            "props": props_by_board.get(b.id, []),
            "character_ids": sorted(
                {link.character_id for link in links if link.storyboard_id == b.id}
            ),
            "prop_ids": sorted({link.prop_id for link in prop_links if link.storyboard_id == b.id}),
        }
        for b in boards
    ]


@router.get("")
async def list_storyboards(session: SessionDep, episode_id: int) -> dict[str, object]:
    """按分集列出全部分镜，按段落序号升序。"""
    boards = list(
        (
            await session.execute(
                select(Storyboard)
                .where(
                    Storyboard.episode_id == episode_id,
                    Storyboard.deleted_at.is_(None),
                )
                .order_by(Storyboard.storyboard_number)
            )
        )
        .scalars()
        .all()
    )
    return ok(await _serialize(session, boards))


async def _active_episode(session: SessionDep, episode_id: int) -> Episode:
    """读取未删除剧集中的有效分集。"""
    episode = await session.scalar(
        select(Episode)
        .join(Drama, Drama.id == Episode.drama_id)
        .where(
            Episode.id == episode_id,
            Episode.deleted_at.is_(None),
            Drama.deleted_at.is_(None),
        )
    )
    if episode is None:
        raise HTTPException(status_code=404, detail="分集不存在")
    return episode


@router.post("", status_code=201)
async def append_storyboard(payload: StoryboardCreate, session: SessionDep) -> dict[str, object]:
    """串行分配本集下一镜头编号。"""
    if not payload.video_prompt.strip():
        raise HTTPException(422, "请填写视频提示词")
    await session.execute(text("BEGIN IMMEDIATE"))
    episode = await _active_episode(session, payload.episode_id)
    if payload.scene_id is not None:
        scene = await session.get(Scene, payload.scene_id)
        if not scene or scene.deleted_at or scene.drama_id != episode.drama_id:
            raise HTTPException(422, "场景不属于当前剧集")
    last = await session.scalar(
        select(func.max(Storyboard.storyboard_number)).where(
            Storyboard.episode_id == payload.episode_id, Storyboard.deleted_at.is_(None)
        )
    )
    board = Storyboard(
        **payload.model_dump(exclude={"character_ids", "prop_ids"}),
        storyboard_number=(last or 0) + 1, status="pending",
    )
    session.add(board)
    await session.flush()
    await _replace_links(session, board, payload.model_dump(), episode.drama_id)
    await session.flush()
    return ok((await _serialize(session, [board]))[0])


@router.get("/review")
async def review(session: SessionDep, episode_id: int) -> dict[str, object]:
    return ok(await review_episode(session, await _active_episode(session, episode_id)))


@router.get("/versions")
async def list_versions(session: SessionDep, episode_id: int) -> dict[str, object]:
    """返回当前分集重拆及恢复前自动归档的历史版本。"""
    episode = await _active_episode(session, episode_id)
    versions = await session.scalars(
        select(EpisodeSnapshot)
        .where(
            EpisodeSnapshot.episode_id == episode.id,
            EpisodeSnapshot.drama_id == episode.drama_id,
            EpisodeSnapshot.snapshot_type == "storyboards",
        )
        .order_by(EpisodeSnapshot.id.desc())
    )
    return ok(
        [
            {
                "id": version.id,
                "label": version.label,
                "created_at": version.created_at,
                "count": len(archived_ids(version)),
            }
            for version in versions
        ]
    )


@router.post("/versions/{version_id}/restore")
async def restore_version(session: SessionDep, version_id: int) -> dict[str, object]:
    """恢复整集历史版本，保留当前镜头以便撤回。"""
    version = await session.get(EpisodeSnapshot, version_id)
    if version is None or version.snapshot_type != "storyboards":
        raise HTTPException(status_code=404, detail="分镜版本不存在")
    episode = await _active_episode(session, version.episode_id)
    if episode.drama_id != version.drama_id:
        raise HTTPException(status_code=409, detail="版本所属剧集不一致")
    count = await restore_storyboards(session, episode, version)
    if not count:
        raise HTTPException(status_code=409, detail="历史分镜不完整，已保留当前版本")
    await session.commit()
    return ok({"episode_id": episode.id, "count": count})


@router.get("/{storyboard_id}")
async def get_storyboard(session: SessionDep, storyboard_id: int) -> dict[str, object]:
    """读取单个分镜详情。"""
    board = await session.get(Storyboard, storyboard_id)
    if board is None or board.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分镜不存在")
    items = await _serialize(session, [board])
    return ok(items[0])


@router.put("/{storyboard_id}")
async def update_storyboard(
    session: SessionDep, storyboard_id: int, payload: StoryboardUpdate
) -> dict[str, object]:
    """人工微调分镜字段；未传的字段保持原值。"""
    # 与归档、生成回填争用时，原子判断当前版本，不能编辑已归档的快照。
    board = await session.scalar(
        update(Storyboard)
        .where(Storyboard.id == storyboard_id, Storyboard.deleted_at.is_(None))
        .values(updated_at=utcnow())
        .returning(Storyboard)
    )
    if board is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分镜不存在")

    episode = await _active_episode(session, board.episode_id)
    data = payload.model_dump(exclude_unset=True)
    frame_changed = any(
        field in data and (data[field] or None) != (getattr(board, field) or None)
        for field in ("image_prompt", "scene_id")
    )
    if "character_ids" in data or "prop_ids" in data:
        before = (await _serialize(session, [board]))[0]
        for key in ("character_ids", "prop_ids"):
            if isinstance(data.get(key), list) and sorted(set(data[key])) != before[key]:
                frame_changed = True
    if frame_changed and board.composed_image:
        board.status = "needs_frame"
    elif board.video_url and board.status != "needs_frame" and (
        frame_changed or any(
            field in data and data[field] != getattr(board, field)
            for field in ("video_prompt", "duration")
        )
    ):
        board.status = "needs_video"
    if payload.scene_id is not None:
        scene = await session.get(Scene, payload.scene_id)
        if not scene or scene.deleted_at or scene.drama_id != episode.drama_id:
            raise HTTPException(status_code=422, detail="场景不属于当前剧集")
    for field in (
        "title",
        "script_scene",
        "location",
        "time",
        "shot_type",
        "angle",
        "movement",
        "description",
        "result",
        "atmosphere",
        "image_prompt",
        "video_prompt",
        "bgm_prompt",
        "sound_effect",
        "duration",
        "scene_id",
    ):
        if field in data:
            setattr(board, field, data[field])

    if "character_ids" in data or "prop_ids" in data:
        await _replace_links(session, board, data, episode.drama_id)

    await session.commit()
    await session.refresh(board)
    items = await _serialize(session, [board])
    return ok(items[0])


async def _replace_links(
    session: SessionDep, board: Storyboard, data: dict[str, object], drama_id: int
) -> None:
    """整体替换角色/道具关联（保留已有造型卡选择）。"""
    if "character_ids" in data and isinstance(data["character_ids"], list):
        old = {
            link.character_id: link.styling_id
            for link in (
                await session.execute(
                    select(StoryboardCharacter).where(StoryboardCharacter.storyboard_id == board.id)
                )
            )
            .scalars()
            .all()
        }
        await session.execute(
            delete(StoryboardCharacter).where(StoryboardCharacter.storyboard_id == board.id)
        )
        for cid in set(data["character_ids"]):
            character = await session.get(Character, cid)
            if not character or character.deleted_at or character.drama_id != drama_id:
                raise HTTPException(status_code=422, detail="角色不属于当前剧集")
            session.add(
                StoryboardCharacter(
                    storyboard_id=board.id, character_id=cid, styling_id=old.get(cid)
                )
            )

    if "prop_ids" in data and isinstance(data["prop_ids"], list):
        await session.execute(
            delete(StoryboardProp).where(StoryboardProp.storyboard_id == board.id)
        )
        for pid in set(data["prop_ids"]):
            prop = await session.get(Prop, pid)
            if not prop or prop.deleted_at or prop.drama_id != drama_id:
                raise HTTPException(status_code=422, detail="道具不属于当前剧集")
            session.add(StoryboardProp(storyboard_id=board.id, prop_id=pid))


@router.delete("/{storyboard_id}")
async def delete_storyboard(session: SessionDep, storyboard_id: int) -> dict[str, object]:
    """删除单个分镜（软删除，保留历史痕迹）。"""
    board = await session.get(Storyboard, storyboard_id)
    if board is None or board.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分镜不存在")
    board.deleted_at = utcnow()
    await session.commit()
    return ok({"id": storyboard_id, "deleted": True})
