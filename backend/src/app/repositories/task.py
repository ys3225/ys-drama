"""任务与素材仓储。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.task import Asset, SysTask, VideoMerge
from app.repositories.base import BaseRepository


class SysTaskRepository(BaseRepository[SysTask]):
    """统一生成任务仓储。SysTask 无 deleted_at，无需软删除过滤。"""

    model = SysTask

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def list_unfinished(self, limit: int = 100) -> list[SysTask]:
        """启动恢复用：扫描 processing/submitting 状态的任务。"""
        stmt = (
            select(SysTask)
            .where(SysTask.status.in_(["processing", "submitting"]))
            .order_by(SysTask.id.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def has_active_task(self, storyboard_id: int) -> bool:
        """防重复提交：同一分镜是否已有运行中任务。"""
        stmt = select(SysTask.id).where(
            SysTask.storyboard_id == storyboard_id,
            SysTask.status.in_(["processing", "submitting"]),
        )
        result = await self.session.execute(stmt.limit(1))
        return result.scalar_one_or_none() is not None

    async def has_active_target(self, field: str, value: int) -> bool:
        """防重复提交：同一目标实体（角色/场景/道具/造型）是否已有运行中任务。"""
        column = getattr(SysTask, field)
        stmt = select(SysTask.id).where(
            column == value,
            SysTask.status.in_(["processing", "submitting"]),
        )
        result = await self.session.execute(stmt.limit(1))
        return result.scalar_one_or_none() is not None

    async def list_tasks(
        self,
        *,
        drama_id: int | None = None,
        task_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[SysTask]:
        """按筛选条件倒序列出任务（最新在前）。"""
        stmt = select(SysTask).order_by(SysTask.id.desc()).limit(limit)
        if drama_id is not None:
            stmt = stmt.where(SysTask.drama_id == drama_id)
        if task_type is not None:
            stmt = stmt.where(SysTask.type == task_type)
        if status is not None:
            stmt = stmt.where(SysTask.status == status)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class AssetRepository(BaseRepository[Asset]):
    model = Asset

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class VideoMergeRepository(BaseRepository[VideoMerge]):
    model = VideoMerge

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
