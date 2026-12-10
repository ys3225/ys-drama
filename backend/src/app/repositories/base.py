"""通用数据访问层：默认排除软删除记录。

所有 CRUD 都走仓储，禁止在 services/api 里手写 deleted_at 过滤，
否则 21 张表里只要漏一处就会把已删除数据读出来。
"""

from __future__ import annotations

from typing import Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Select

from app.models.base import Base, utcnow

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    """泛型仓储，子类只需声明 model。"""

    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def _base_query(self, *, include_deleted: bool = False) -> Select[tuple[ModelT]]:
        """构造基础查询；模型有 deleted_at 时自动加过滤。"""
        stmt = select(self.model)
        if not include_deleted and hasattr(self.model, "deleted_at"):
            stmt = stmt.where(self.model.deleted_at.is_(None))  # type: ignore[attr-defined]
        return stmt

    async def get(self, pk: int, *, include_deleted: bool = False) -> ModelT | None:
        """按主键取单条。"""
        stmt = self._base_query(include_deleted=include_deleted).where(self.model.id == pk)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        include_deleted: bool = False,
        order_by: str = "id",
        **filters: object,
    ) -> list[ModelT]:
        """按条件列出，filters 的键必须是模型字段名。"""
        stmt = self._base_query(include_deleted=include_deleted)
        for key, value in filters.items():
            if value is None or not hasattr(self.model, key):
                continue
            stmt = stmt.where(getattr(self.model, key) == value)
        column = getattr(self.model, order_by, None)
        if column is not None:
            stmt = stmt.order_by(column.desc())
        result = await self.session.execute(stmt.offset(offset).limit(limit))
        return list(result.scalars().all())

    async def count(self, *, include_deleted: bool = False, **filters: object) -> int:
        """按条件统计条数。"""
        stmt = select(func.count()).select_from(self.model)
        if not include_deleted and hasattr(self.model, "deleted_at"):
            stmt = stmt.where(self.model.deleted_at.is_(None))  # type: ignore[attr-defined]
        for key, value in filters.items():
            if value is None or not hasattr(self.model, key):
                continue
            stmt = stmt.where(getattr(self.model, key) == value)
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def add(self, entity: ModelT) -> ModelT:
        """新增并 flush 以取得自增主键。"""
        self.session.add(entity)
        await self.session.flush()
        return entity

    async def soft_delete(self, entity: ModelT) -> ModelT:
        """软删除；模型无 deleted_at 时退化为物理删除。"""
        if hasattr(entity, "deleted_at"):
            entity.deleted_at = utcnow()  # type: ignore[attr-defined]
            await self.session.flush()
            return entity
        await self.session.delete(entity)
        await self.session.flush()
        return entity

    async def hard_delete(self, entity: ModelT) -> None:
        """物理删除（仅配置类表使用）。"""
        await self.session.delete(entity)
        await self.session.flush()
