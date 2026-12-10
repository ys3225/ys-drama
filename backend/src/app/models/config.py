"""配置域：AI 服务配置、厂商预设、风格预设、应用设置。

这四张表在原项目里都没有 deleted_at（硬删除），故不继承 SoftDeleteMixin。
"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, utcnow


class AIServiceConfig(Base, TimestampMixin):
    """一条 AI 服务配置（文本/图片/视频），api_key 存 Fernet 密文。"""

    __tablename__ = "ai_service_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_type: Mapped[str] = mapped_column("service_type", String, nullable=False, index=True)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    base_url: Mapped[str] = mapped_column("base_url", String, nullable=False)
    api_key: Mapped[str] = mapped_column("api_key", String, nullable=False)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    endpoint: Mapped[str | None] = mapped_column(String, nullable=True)
    query_endpoint: Mapped[str | None] = mapped_column("query_endpoint", String, nullable=True)
    priority: Mapped[int | None] = mapped_column(Integer, default=0)
    is_default: Mapped[bool | None] = mapped_column("is_default", Boolean, default=False)
    is_active: Mapped[bool | None] = mapped_column("is_active", Boolean, default=True)
    settings: Mapped[str | None] = mapped_column(String, nullable=True)


class AIServiceProvider(Base, TimestampMixin):
    """厂商预设：新建配置时预填 URL 与模型列表。"""

    __tablename__ = "ai_service_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column("display_name", String, nullable=True)
    service_type: Mapped[str] = mapped_column("service_type", String, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String, nullable=False, index=True)
    default_url: Mapped[str | None] = mapped_column("default_url", String, nullable=True)
    preset_models: Mapped[str | None] = mapped_column("preset_models", String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    is_active: Mapped[bool | None] = mapped_column("is_active", Boolean, default=True)


class StylePreset(Base, TimestampMixin):
    """风格预设：value 唯一（与原项目 DDL 的唯一索引一致）。"""

    __tablename__ = "style_presets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    prompt: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    sort_order: Mapped[int | None] = mapped_column("sort_order", Integer, default=0)
    is_active: Mapped[bool | None] = mapped_column("is_active", Boolean, default=True)


class AppSetting(Base):
    """键值型应用设置（字符串主键，无自增 id）。"""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, default=utcnow, onupdate=utcnow, nullable=False)
