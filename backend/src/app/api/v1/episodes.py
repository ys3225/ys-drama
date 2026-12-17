"""分集 CRUD 路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.config import AIServiceConfig
from app.models.drama import Episode
from app.repositories.drama import DramaRepository, EpisodeRepository, EpisodeSnapshotRepository
from app.schemas.drama import EpisodeCreate, EpisodeOut, EpisodeUpdate
from app.services.script_versions import (
    ScriptConflictError,
    get_script_version,
    save_script_version,
)

router = APIRouter(prefix="/episodes", tags=["episodes"])


async def _check_bindings(session: SessionDep, payload: EpisodeCreate | EpisodeUpdate) -> None:
    """分集只能明确选择已启用且类型匹配的服务，也可置空恢复跟随默认。"""
    for kind, config_id in (("image", payload.image_config_id), ("video", payload.video_config_id)):
        if config_id is None:
            continue
        config = await session.get(AIServiceConfig, config_id)
        if not config or not config.is_active or config.service_type != kind:
            raise HTTPException(422, f"请重新选择可用的 {kind} 配置")


def _to_out(entity: Episode) -> dict[str, object]:
    """ORM → 响应字典。"""
    return EpisodeOut.model_validate(entity).model_dump(mode="json")


@router.get("")
async def list_episodes(
    session: SessionDep,
    drama_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, object]:
    """列出分集；传 drama_id 时按剧集过滤。"""
    repo = EpisodeRepository(session)
    if drama_id is not None:
        items = await repo.list_by_drama(drama_id)
        total = len(items)
    else:
        offset = (max(page, 1) - 1) * max(page_size, 1)
        items = await repo.list(offset=offset, limit=min(max(page_size, 1), 100))
        total = await repo.count()
    return ok(
        {
            "items": [_to_out(item) for item in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_episode(
    session: SessionDep,
    payload: EpisodeCreate,
) -> dict[str, object]:
    """新建分集；剧集必须存在。"""
    await session.execute(text("BEGIN IMMEDIATE"))
    drama = await DramaRepository(session).get(payload.drama_id)
    if drama is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="剧集不存在")
    repo = EpisodeRepository(session)
    if await repo.get_by_number(payload.drama_id, payload.episode_number):
        raise HTTPException(409, "集号已被使用，请刷新分集列表后重试")
    await _check_bindings(session, payload)
    episode = await repo.add(Episode(**payload.model_dump()))
    drama.total_episodes = await repo.count(drama_id=drama.id)
    return ok(_to_out(episode), "created")


@router.get("/{episode_id}")
async def get_episode(
    session: SessionDep,
    episode_id: int,
) -> dict[str, object]:
    """分集详情。"""
    episode = await EpisodeRepository(session).get(episode_id)
    if episode is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    return ok(_to_out(episode))


@router.put("/{episode_id}")
async def update_episode(
    session: SessionDep,
    episode_id: int,
    payload: EpisodeUpdate,
) -> dict[str, object]:
    """更新分集（含剧本内容保存）。"""
    if {"image_config_id", "video_config_id"} & payload.model_fields_set:
        await session.execute(text("BEGIN IMMEDIATE"))
    repo = EpisodeRepository(session)
    episode = await repo.get(episode_id)
    if episode is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    await _check_bindings(session, payload)
    fields = payload.model_dump(exclude_unset=True)
    if "script_content" in fields:
        try:
            await save_script_version(session, episode, fields.pop("script_content"))
        except ScriptConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    for key, value in fields.items():
        setattr(episode, key, value)
    await session.flush()
    return ok(_to_out(episode), "updated")


@router.get("/{episode_id}/script-versions")
async def list_script_versions(
    session: SessionDep, episode_id: int, page: int = Query(1, ge=1)
) -> dict[str, object]:
    """按时间倒序列出剧本快照摘要，打开指定版本时再取全文。"""
    episode = await EpisodeRepository(session).get(episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="分集不存在")
    repo = EpisodeSnapshotRepository(session)
    filters = {"episode_id": episode.id, "drama_id": episode.drama_id, "snapshot_type": "script"}
    rows = await repo.list(offset=(page - 1) * 20, limit=20, **filters)
    return ok(
        {
            "total": await repo.count(**filters),
            "items": [
                {"id": row.id, "created_at": row.created_at, "label": row.label}
                for row in rows
            ],
        }
    )


@router.get("/{episode_id}/script-versions/{version_id}")
async def read_script_version(
    session: SessionDep, episode_id: int, version_id: int
) -> dict[str, object]:
    """预览本集指定版本的完整剧本，恢复时使用普通保存流程以保留当前版本。"""
    episode = await EpisodeRepository(session).get(episode_id)
    if episode is None:
        raise HTTPException(status_code=404, detail="分集不存在")
    version = await get_script_version(session, episode, version_id)
    if version is None:
        raise HTTPException(status_code=404, detail="剧本版本不存在")
    return ok({"id": version.id, "script_content": version.payload})


@router.delete("/{episode_id}")
async def delete_episode(
    session: SessionDep,
    episode_id: int,
) -> dict[str, object]:
    """软删除分集。"""
    repo = EpisodeRepository(session)
    episode = await repo.get(episode_id)
    if episode is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    try:
        await repo.soft_delete(episode)
        drama = await DramaRepository(session).get(episode.drama_id)
        if drama:
            drama.total_episodes = await repo.count(drama_id=episode.drama_id)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="分集存在关联数据，无法删除") from exc
    return ok({"id": episode_id}, "deleted")
