"""分镜 API：查询某集分镜、单条编辑、删除。

分镜由 storyboard_breaker Agent 生成（见 api/v1/agent.py 的 break-storyboards），
这里负责把它读出来给人看、允许人工微调，以及给前端生视频按钮提供数据。
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, select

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

router = APIRouter(prefix="/storyboards", tags=["storyboards"])


class StoryboardUpdate(BaseModel):
    """可人工编辑的字段，全部可选；只更新传入的字段。"""

    title: str | None = None
    location: str | None = None
    time: str | None = None
    shot_type: str | None = None
    angle: str | None = None
    movement: str | None = None
    description: str | None = None
    result: str | None = None
    atmosphere: str | None = None
    image_prompt: str | None = None
    video_prompt: str | None = None
    bgm_prompt: str | None = None
    sound_effect: str | None = None
    duration: int | None = None
    scene_id: int | None = None
    character_ids: list[int] | None = None
    prop_ids: list[int] | None = None


async def _serialize(session: SessionDep, boards: list[Storyboard]) -> list[dict[str, object]]:
    """把分镜连同角色/道具/s场景名一起序列化（列表页要展示名字而非 id）。"""
    if not boards:
        return []
    ids = [b.id for b in boards]

    links = list(
        (
            await session.execute(
                select(StoryboardCharacter).where(
                    StoryboardCharacter.storyboard_id.in_(ids)
                )
            )
        )
        .scalars()
        .all()
    )
    prop_links = list(
        (
            await session.execute(
                select(StoryboardProp).where(StoryboardProp.storyboard_id.in_(ids))
            )
        )
        .scalars()
        .all()
    )
    char_ids = {link.character_id for link in links}
    props_ids = {link.prop_id for link in prop_links}
    scenes_ids = {b.scene_id for b in boards if b.scene_id}
    styling_ids = {link.styling_id for link in links if link.styling_id}

    chars = (
        (
            await session.execute(select(Character).where(Character.id.in_(char_ids)))
        )
        .scalars()
        .all()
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
                "styling_name": styling_by_id.get(link.styling_id)
                if link.styling_id
                else None,
            }
        )
    props_by_board: dict[int, list[dict[str, object]]] = {}
    for link in prop_links:
        props_by_board.setdefault(link.storyboard_id, []).append(
            {"prop_id": link.prop_id, "name": prop_by_id.get(link.prop_id)}
        )

    return [
        {
            "id": b.id,
            "episode_id": b.episode_id,
            "storyboard_number": b.storyboard_number,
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
            "composed_image": b.composed_image,
            "characters": links_by_board.get(b.id, []),
            "props": props_by_board.get(b.id, []),
            "character_ids": sorted(
                {link.character_id for link in links if link.storyboard_id == b.id}
            ),
            "prop_ids": sorted(
                {link.prop_id for link in prop_links if link.storyboard_id == b.id}
            ),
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
    board = await session.get(Storyboard, storyboard_id)
    if board is None or board.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分镜不存在")

    data = payload.model_dump(exclude_unset=True)
    for field in (
        "title",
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
        await _replace_links(session, board, data)

    await session.commit()
    await session.refresh(board)
    items = await _serialize(session, [board])
    return ok(items[0])


async def _replace_links(
    session: SessionDep, board: Storyboard, data: dict[str, object]
) -> None:
    """整体替换角色/道具关联（保留已有造型卡选择）。"""
    if "character_ids" in data and isinstance(data["character_ids"], list):
        old = {
            link.character_id: link.styling_id
            for link in (
                await session.execute(
                    select(StoryboardCharacter).where(
                        StoryboardCharacter.storyboard_id == board.id
                    )
                )
            )
            .scalars()
            .all()
        }
        await session.execute(
            delete(StoryboardCharacter).where(StoryboardCharacter.storyboard_id == board.id)
        )
        for cid in data["character_ids"]:
            if not isinstance(cid, int):
                continue
            if await session.get(Character, cid) is None:
                continue
            session.add(
                StoryboardCharacter(
                    storyboard_id=board.id, character_id=cid, styling_id=old.get(cid)
                )
            )

    if "prop_ids" in data and isinstance(data["prop_ids"], list):
        await session.execute(
            delete(StoryboardProp).where(StoryboardProp.storyboard_id == board.id)
        )
        for pid in data["prop_ids"]:
            if not isinstance(pid, int):
                continue
            if await session.get(Prop, pid) is None:
                continue
            session.add(StoryboardProp(storyboard_id=board.id, prop_id=pid))


@router.delete("/{storyboard_id}")
async def delete_storyboard(session: SessionDep, storyboard_id: int) -> dict[str, object]:
    """删除单个分镜（软删除，保留历史痕迹）。"""
    board = await session.get(Storyboard, storyboard_id)
    if board is None or board.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分镜不存在")
    board.deleted_at = datetime.now(UTC)
    await session.commit()
    return ok({"id": storyboard_id, "deleted": True})
