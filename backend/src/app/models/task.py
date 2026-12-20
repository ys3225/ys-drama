"""任务资产域：统一生成任务、视频合成任务、素材库。"""

from __future__ import annotations

from sqlalchemy import JSON, Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin, utcnow


class SysTask(Base):
    """图片/视频共用的统一生成任务表。

    params 用 JSON 列，SQLAlchemy 会自动序列化，避免各处手写 json.dumps。
    """

    __tablename__ = "sys_task"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    config_id: Mapped[int | None] = mapped_column("config_id", Integer, nullable=True)
    config_base_url: Mapped[str | None] = mapped_column("config_base_url", String, nullable=True)
    stage: Mapped[str | None] = mapped_column(String, nullable=True)
    error_code: Mapped[str | None] = mapped_column("error_code", String, nullable=True)
    type: Mapped[str] = mapped_column(String, nullable=False, index=True)
    storyboard_id: Mapped[int | None] = mapped_column("storyboard_id", Integer, nullable=True)
    drama_id: Mapped[int | None] = mapped_column("drama_id", Integer, nullable=True, index=True)
    scene_id: Mapped[int | None] = mapped_column("scene_id", Integer, nullable=True)
    character_id: Mapped[int | None] = mapped_column("character_id", Integer, nullable=True)
    styling_id: Mapped[int | None] = mapped_column("styling_id", Integer, nullable=True)
    prop_id: Mapped[int | None] = mapped_column("prop_id", Integer, nullable=True)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    params: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    task_id: Mapped[str | None] = mapped_column("task_id", String, nullable=True, index=True)
    result_url: Mapped[str | None] = mapped_column("result_url", String, nullable=True)
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)
    cost_info: Mapped[str | None] = mapped_column("cost_info", String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, default="processing", index=True)
    error_msg: Mapped[str | None] = mapped_column("error_msg", String, nullable=True)
    poll_attempts: Mapped[int] = mapped_column(
        "poll_attempts", Integer, default=0, nullable=False
    )
    """已完成的轮询次数。落库而不是放内存：断点恢复后阶梯必须接着走，
    否则一个跑了 10 分钟的视频任务重启后又从 5 秒一次开始，白刷供应商接口。"""
    created_at: Mapped[str] = mapped_column(String, default=utcnow, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, default=utcnow, onupdate=utcnow, nullable=False)
    completed_at: Mapped[str | None] = mapped_column("completed_at", String, nullable=True)


class VideoMerge(Base, SoftDeleteMixin):
    """整集合成任务（原表无 updated_at，故不继承 TimestampMixin）。"""

    __tablename__ = "video_merges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[int | None] = mapped_column("episode_id", Integer, nullable=True, index=True)
    drama_id: Mapped[int | None] = mapped_column("drama_id", Integer, nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, default="pending")
    scenes: Mapped[str | None] = mapped_column(String, nullable=True)
    merged_url: Mapped[str | None] = mapped_column("merged_url", String, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    task_id: Mapped[str | None] = mapped_column("task_id", String, nullable=True)
    error_msg: Mapped[str | None] = mapped_column("error_msg", String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default=utcnow, nullable=False)
    completed_at: Mapped[str | None] = mapped_column("completed_at", String, nullable=True)


class Asset(Base, TimestampMixin, SoftDeleteMixin):
    """素材库：生成结果统一登记，便于预览与复用。"""

    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int | None] = mapped_column("drama_id", Integer, nullable=True, index=True)
    episode_id: Mapped[int | None] = mapped_column("episode_id", Integer, nullable=True, index=True)
    storyboard_id: Mapped[int | None] = mapped_column("storyboard_id", Integer, nullable=True)
    storyboard_num: Mapped[int | None] = mapped_column("storyboard_num", Integer, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    type: Mapped[str | None] = mapped_column(String, nullable=True)
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    thumbnail_url: Mapped[str | None] = mapped_column("thumbnail_url", String, nullable=True)
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)
    file_size: Mapped[int | None] = mapped_column("file_size", Integer, nullable=True)
    mime_type: Mapped[str | None] = mapped_column("mime_type", String, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    format: Mapped[str | None] = mapped_column(String, nullable=True)
    image_gen_id: Mapped[int | None] = mapped_column("image_gen_id", Integer, nullable=True)
    video_gen_id: Mapped[int | None] = mapped_column("video_gen_id", Integer, nullable=True)
    is_favorite: Mapped[bool | None] = mapped_column("is_favorite", Boolean, default=False)
    view_count: Mapped[int | None] = mapped_column("view_count", Integer, default=0)
    details: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    """生成元信息：provider/model/校验和/探测工具/是否占位素材。"""
    video_type: Mapped[str | None] = mapped_column(
        "video_type", String, nullable=True, default="internal"
    )
    """视频来源类型：internal 站内生成 / imported 外部导入 / composed 系统合成。"""
    source_platform: Mapped[str | None] = mapped_column(
        "source_platform", String, nullable=True
    )
    """外部来源平台（如 jimeng / manual_upload），仅 imported 有值。"""
    source_ref: Mapped[str | None] = mapped_column("source_ref", String, nullable=True)
    """外部来源引用（平台任务 ID 等），用于同一来源的幂等与版本追踪。"""
    checksum_sha256: Mapped[str | None] = mapped_column(
        "checksum_sha256", String, nullable=True
    )
    version: Mapped[int | None] = mapped_column("version", Integer, nullable=True, default=1)
    imported_at: Mapped[str | None] = mapped_column("imported_at", String, nullable=True)
