"""剧集 CRUD 路由。路由层只做参数校验 + 调仓储 + 返回，不写业务逻辑。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import IntegrityError

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.drama import Drama
from app.repositories.drama import DramaRepository
from app.schemas.drama import DramaCreate, DramaOut, DramaUpdate

router = APIRouter(prefix="/dramas", tags=["dramas"])


def _to_out(entity: Drama) -> dict[str, object]:
    """ORM → 响应字典。"""
    return DramaOut.model_validate(entity).model_dump(mode="json")


@router.get("")
async def list_dramas(
    session: SessionDep,
    page: int = 1,
    page_size: int = 20,
    q: str = "",
    sort: Literal["recent", "title", "id"] = "id",
) -> dict[str, object]:
    """分页列出剧集（默认按 id 倒序）。"""
    repo = DramaRepository(session)
    page_size = min(max(page_size, 1), 100)
    page = max(page, 1)
    items, total = await repo.library(q.strip(), sort, (page - 1) * page_size, page_size)
    return ok(
        {
            "items": [{**_to_out(item), **info} for item, info in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_drama(
    session: SessionDep,
    payload: DramaCreate,
) -> dict[str, object]:
    """新建剧集。"""
    data = payload.model_dump(exclude_unset=True)
    data.setdefault("total_episodes", 0)
    drama = await DramaRepository(session).add(Drama(**data))
    return ok(_to_out(drama), "created")


@router.get("/{drama_id}")
async def get_drama(
    session: SessionDep,
    drama_id: int,
) -> dict[str, object]:
    """剧集详情；不存在或已删除时 404。"""
    drama = await DramaRepository(session).get(drama_id)
    if drama is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="剧集不存在")
    return ok(_to_out(drama))


@router.put("/{drama_id}")
async def update_drama(
    session: SessionDep,
    drama_id: int,
    payload: DramaUpdate,
) -> dict[str, object]:
    """更新剧集；只更新请求里显式给出的字段。"""
    repo = DramaRepository(session)
    drama = await repo.get(drama_id)
    if drama is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="剧集不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(drama, key, value)
    await session.flush()
    return ok(_to_out(drama), "updated")


@router.delete("/{drama_id}")
async def delete_drama(
    session: SessionDep,
    drama_id: int,
) -> dict[str, object]:
    """软删除剧集。"""
    repo = DramaRepository(session)
    drama = await repo.get(drama_id)
    if drama is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="剧集不存在")
    try:
        await repo.soft_delete(drama)
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="剧集存在关联数据，无法删除") from exc
    return ok({"id": drama_id}, "deleted")
