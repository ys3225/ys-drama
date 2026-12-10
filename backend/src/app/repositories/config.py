"""配置域仓储：AI 配置、厂商预设、风格预设、应用设置、Agent 绑定。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentBinding
from app.models.config import AIServiceConfig, AIServiceProvider, AppSetting, StylePreset
from app.repositories.base import BaseRepository


class AIServiceConfigRepository(BaseRepository[AIServiceConfig]):
    model = AIServiceConfig

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class AIServiceProviderRepository(BaseRepository[AIServiceProvider]):
    model = AIServiceProvider

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class StylePresetRepository(BaseRepository[StylePreset]):
    model = StylePreset

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)


class AppSettingRepository(BaseRepository[AppSetting]):
    """app_settings 主键是字符串 key，覆写 get_by_key。"""

    model = AppSetting

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_by_key(self, key: str) -> AppSetting | None:
        return await self.session.get(AppSetting, key)


class AgentBindingRepository(BaseRepository[AgentBinding]):
    """agent_bindings 主键是 agent_type。"""

    model = AgentBinding

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_by_type(self, agent_type: str) -> AgentBinding | None:
        return await self.session.get(AgentBinding, agent_type)
