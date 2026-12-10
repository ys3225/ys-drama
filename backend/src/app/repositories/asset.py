"""资产域仓储：角色/造型/场景/道具/分镜。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import (
    Character,
    CharacterStyling,
    Prop,
    Scene,
    Storyboard,
)
from app.repositories.base import BaseRepository


class CharacterRepository(BaseRepository[Character]):
    model = Character

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class CharacterStylingRepository(BaseRepository[CharacterStyling]):
    model = CharacterStyling

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class SceneRepository(BaseRepository[Scene]):
    model = Scene

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class PropRepository(BaseRepository[Prop]):
    model = Prop

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class StoryboardRepository(BaseRepository[Storyboard]):
    """分镜仓储，附带按分集查询与批量替换。"""

    model = Storyboard

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def list_by_episode(self, episode_id: int, limit: int = 500) -> list[Storyboard]:
        """按分集列出分镜（按分镜号升序）。"""
        stmt = (
            self._base_query()
            .where(Storyboard.episode_id == episode_id)
            .order_by(Storyboard.storyboard_number.asc())
        )
        result = await self.session.execute(stmt.limit(limit))
        return list(result.scalars().all())
