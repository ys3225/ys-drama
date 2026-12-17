"""任务与素材仓储。"""

from __future__ import annotations

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Storyboard
from app.models.drama import Episode
from app.models.task import Asset, SysTask, VideoMerge
from app.repositories.base import BaseRepository


class SysTaskRepository(BaseRepository[SysTask]):
    """统一生成任务仓储。SysTask 无 deleted_at，无需软删除过滤。"""

    model = SysTask

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def begin_reservation(self) -> None:
        """在读目标、查重之前先获取 SQLite 写锁，提交后立即释放。

        创建与重试必须共用此事务边界，以免两个并发请求都先读到“无活动任务”。
        仅在新请求的首个数据库操作中调用，不在事务内等待通道或供应商。
        """
        await self.session.execute(text("BEGIN IMMEDIATE"))

    async def active_count(self) -> int:
        """同一数据库所有排队中和执行中的生成任务总数。"""
        stmt = select(func.count(SysTask.id)).where(
            SysTask.status.in_(["processing", "submitting"])
        )
        return int(await self.session.scalar(stmt) or 0)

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
        episode_id: int | None = None,
        include_active: bool = False,
        before_id: int | None = None,
    ) -> list[SysTask]:
        """按分集过滤分镜，保留同剧共享资产；可附加分页外的活动任务。"""
        stmt = select(SysTask).order_by(SysTask.id.desc())
        if drama_id is not None:
            stmt = stmt.where(SysTask.drama_id == drama_id)
        if episode_id is not None:
            drama = select(Episode.drama_id).where(
                Episode.id == episode_id, Episode.deleted_at.is_(None)
            )
            boards = select(Storyboard.id).where(Storyboard.episode_id == episode_id)
            stmt = stmt.where(
                SysTask.drama_id.in_(drama),
                or_(SysTask.storyboard_id.is_(None), SysTask.storyboard_id.in_(boards)),
            )
        if before_id is not None:
            stmt = stmt.where(SysTask.id < before_id)
        if task_type is not None:
            stmt = stmt.where(SysTask.type == task_type)
        if status is not None:
            stmt = stmt.where(SysTask.status == status)
        if include_active:
            latest = stmt.with_only_columns(SysTask.id).limit(limit)
            stmt = stmt.where(
                or_(SysTask.id.in_(latest), SysTask.status.in_(["processing", "submitting"]))
            )
        else:
            stmt = stmt.limit(limit)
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
