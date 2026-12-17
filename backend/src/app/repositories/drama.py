"""剧集/分集仓储。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Storyboard
from app.models.drama import Drama, Episode, EpisodeSnapshot
from app.models.task import Asset
from app.repositories.base import BaseRepository


class DramaRepository(BaseRepository[Drama]):
    """剧集仓储。"""

    model = Drama

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def library(
        self, query: str, sort: str, offset: int, limit: int
    ) -> tuple[list[tuple[Drama, dict[str, object]]], int]:
        """按最近修改的分集汇总，不加载剧本正文。"""
        base = self._base_query()
        if query:
            base = base.where(Drama.title.icontains(query, autoescape=True))
        total = await self.session.scalar(select(func.count()).select_from(base.subquery()))
        shots = (
            select(
                Storyboard.episode_id,
                func.count().label("shots"),
                func.count(func.nullif(Storyboard.video_url, "")).label("ready"),
                func.sum(Storyboard.duration).label("seconds"),
                func.max(Storyboard.updated_at).label("modified"),
                func.max(Storyboard.composed_image).label("still"),
            )
            .where(Storyboard.deleted_at.is_(None))
            .group_by(Storyboard.episode_id)
            .subquery()
        )
        edited = func.max(Episode.updated_at, func.coalesce(shots.c.modified, ""))
        recent = (
            select(
                Episode.drama_id,
                Episode.id.label("episode_id"),
                Episode.episode_number,
                Episode.thumbnail,
                shots.c.shots,
                shots.c.ready,
                shots.c.seconds,
                shots.c.still,
                edited.label("edited"),
                func.row_number()
                .over(partition_by=Episode.drama_id, order_by=(edited.desc(), Episode.id.desc()))
                .label("rank"),
            )
            .outerjoin(shots, shots.c.episode_id == Episode.id)
            .where(Episode.deleted_at.is_(None))
            .subquery()
        )
        cover = (
            select(Asset.url)
            .where(
                Asset.drama_id == Drama.id,
                Asset.type == "image",
                Asset.deleted_at.is_(None),
                Asset.url.startswith("/static/"),
                Asset.width > Asset.height,
            )
            .order_by(Asset.is_favorite.desc(), Asset.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        activity = func.max(Drama.updated_at, func.coalesce(recent.c.edited, ""))
        stmt = base.outerjoin(
            recent, (recent.c.drama_id == Drama.id) & (recent.c.rank == 1)
        ).add_columns(
            recent.c.episode_id,
            recent.c.episode_number,
            recent.c.shots,
            recent.c.ready,
            recent.c.seconds,
            activity.label("activity"),
            func.coalesce(Drama.thumbnail, recent.c.thumbnail, cover, recent.c.still).label(
                "cover"
            ),
        )
        if sort == "recent":
            stmt = stmt.order_by(activity.desc())
        elif sort == "title":
            stmt = stmt.order_by(Drama.title)
        rows = await self.session.execute(
            stmt.order_by(Drama.id.desc()).offset(offset).limit(limit)
        )
        return [
            (
                row[0],
                dict(
                    zip(
                        (
                            "episode_id",
                            "episode_number",
                            "shots",
                            "ready",
                            "seconds",
                            "activity",
                            "cover",
                        ),
                        row[1:],
                        strict=True,
                    )
                ),
            )
            for row in rows
        ], int(total or 0)


class EpisodeRepository(BaseRepository[Episode]):
    """分集仓储，附带按剧集/集号查询。"""

    model = Episode

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_by_number(self, drama_id: int, episode_number: int) -> Episode | None:
        """按剧集 + 集号定位分集。"""
        items = await self.list(drama_id=drama_id, episode_number=episode_number, limit=1)
        return items[0] if items else None

    async def list_by_drama(self, drama_id: int, limit: int | None = None) -> list[Episode]:
        """列出某剧集下的全部分集（按集号升序）。"""
        stmt = (
            self._base_query()
            .where(Episode.drama_id == drama_id)
            .order_by(Episode.episode_number.asc())
        )
        result = await self.session.execute(stmt.limit(limit))
        return list(result.scalars().all())


class EpisodeSnapshotRepository(BaseRepository[EpisodeSnapshot]):
    """分集快照仓储。"""

    model = EpisodeSnapshot

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
