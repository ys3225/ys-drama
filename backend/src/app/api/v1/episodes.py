"""分集 CRUD 路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import IntegrityError

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.drama import Episode
from app.repositories.drama import DramaRepository, EpisodeRepository
from app.schemas.drama import EpisodeCreate, EpisodeOut, EpisodeUpdate

router = APIRouter(prefix="/episodes", tags=["episodes"])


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
    drama = await DramaRepository(session).get(payload.drama_id)
    if drama is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="剧集不存在")
    episode = await EpisodeRepository(session).add(Episode(**payload.model_dump()))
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
    repo = EpisodeRepository(session)
    episode = await repo.get(episode_id)
    if episode is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(episode, key, value)
    await session.flush()
    return ok(_to_out(episode), "updated")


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
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="分集存在关联数据，无法删除") from exc
    return ok({"id": episode_id}, "deleted")
