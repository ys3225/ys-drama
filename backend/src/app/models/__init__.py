"""模型包：集中导出，保证 Base.metadata 在 init_db 时已注册全部 21 张表。"""

from app.models.agent import AgentBinding
from app.models.asset import (
    Character,
    CharacterStyling,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.base import Base, SoftDeleteMixin, TimestampMixin, utcnow
from app.models.config import AIServiceConfig, AIServiceProvider, AppSetting, StylePreset
from app.models.drama import Drama, Episode, EpisodeSnapshot
from app.models.import_job import AssetMount, ImportBatch, ImportItem
from app.models.task import Asset, SysTask, VideoMerge

__all__ = [
    "AssetMount",
    "AIServiceConfig",
    "AIServiceProvider",
    "AgentBinding",
    "AppSetting",
    "Asset",
    "Base",
    "Character",
    "CharacterStyling",
    "Drama",
    "Episode",
    "EpisodeCharacter",
    "EpisodeProp",
    "EpisodeScene",
    "EpisodeSnapshot",
    "ImportBatch",
    "ImportItem",
    "Prop",
    "Scene",
    "SoftDeleteMixin",
    "Storyboard",
    "StoryboardCharacter",
    "StoryboardProp",
    "SysTask",
    "TimestampMixin",
    "VideoMerge",
    "utcnow",
]
