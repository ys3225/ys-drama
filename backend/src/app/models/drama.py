"""内容域：剧集、分集、分集快照。"""

from __future__ import annotations

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class Drama(Base, TimestampMixin, SoftDeleteMixin):
    """剧集（一部短剧）。"""

    __tablename__ = "dramas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    genre: Mapped[str | None] = mapped_column(String, nullable=True)
    style: Mapped[str | None] = mapped_column(String, default="3d")
    aspect_ratio: Mapped[str | None] = mapped_column("aspect_ratio", String, default="16:9")
    total_episodes: Mapped[int | None] = mapped_column("total_episodes", Integer, default=1)
    total_duration: Mapped[int | None] = mapped_column("total_duration", Integer, default=0)
    status: Mapped[str] = mapped_column(String, nullable=False, default="draft")
    thumbnail: Mapped[str | None] = mapped_column(String, nullable=True)
    tags: Mapped[str | None] = mapped_column(String, nullable=True)
    # 注意：metadata 是 SQLAlchemy 保留属性名，Python 侧改用 extra_metadata，列名保持 metadata
    extra_metadata: Mapped[str | None] = mapped_column("metadata", String, nullable=True)


class Episode(Base, TimestampMixin, SoftDeleteMixin):
    """分集（剧集下的一集）。"""

    __tablename__ = "episodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    episode_number: Mapped[int] = mapped_column("episode_number", Integer, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str | None] = mapped_column(String, nullable=True)
    script_content: Mapped[str | None] = mapped_column("script_content", String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, default=0)
    status: Mapped[str | None] = mapped_column(String, default="draft")
    video_url: Mapped[str | None] = mapped_column("video_url", String, nullable=True)
    thumbnail: Mapped[str | None] = mapped_column(String, nullable=True)
    image_config_id: Mapped[int | None] = mapped_column("image_config_id", Integer, nullable=True)
    video_config_id: Mapped[int | None] = mapped_column("video_config_id", Integer, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String, default="720p")
    video_stale: Mapped[bool] = mapped_column("video_stale", Boolean, nullable=False, default=False)
    """剧本或分镜视频已更新但尚未重新合成；旧成片仍保留可看。"""


class EpisodeSnapshot(Base, TimestampMixin):
    """分集快照：保存剧本或分镜的历史版本（无软删除）。"""

    __tablename__ = "episode_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    snapshot_type: Mapped[str] = mapped_column("snapshot_type", String, nullable=False)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    payload: Mapped[str] = mapped_column(String, nullable=False)
