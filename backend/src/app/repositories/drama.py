"""剧集/分集仓储。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.drama import Drama, Episode, EpisodeSnapshot
from app.repositories.base import BaseRepository


class DramaRepository(BaseRepository[Drama]):
    """剧集仓储。"""

    model = Drama

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class EpisodeRepository(BaseRepository[Episode]):
    """分集仓储，附带按剧集/集号查询。"""

    model = Episode

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_by_number(self, drama_id: int, episode_number: int) -> Episode | None:
        """按剧集 + 集号定位分集。"""
        items = await self.list(drama_id=drama_id, episode_number=episode_number, limit=1)
        return items[0] if items else None

    async def list_by_drama(self, drama_id: int, limit: int = 100) -> list[Episode]:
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
