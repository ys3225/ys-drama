"""外部内容导入：批次、子项与素材挂载记录。"""

from __future__ import annotations

from sqlalchemy import JSON, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ImportBatch(Base, TimestampMixin):
    """一次从前端发起的导入（目标剧/集与挂载方式在创建时确定）。"""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    target_mode: Mapped[str] = mapped_column("target_mode", String, nullable=False)
    """existing 追加到已有剧 / new 新建剧。"""
    episode_mode: Mapped[str] = mapped_column("episode_mode", String, nullable=False, default="auto")
    mount_mode: Mapped[str] = mapped_column("mount_mode", String, nullable=False)
    """episode_film / storyboard_replace / storyboard_append。"""
    source_platform: Mapped[str | None] = mapped_column(
        "source_platform", String, nullable=True, default="manual_upload"
    )
    drama_created: Mapped[bool] = mapped_column("drama_created", Integer, nullable=False, default=0)
    episode_created: Mapped[bool] = mapped_column("episode_created", Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column("status", String, nullable=False, default="open")
    """open 未导入子项 / completed 全部成功 / partial 部分失败 / failed 全部失败。"""
    summary: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)


class ImportItem(Base, TimestampMixin):
    """导入批次下的单个文件处理结果，失败也落库便于前端展示原因。"""

    __tablename__ = "import_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column("batch_id", Integer, nullable=False, index=True)
    kind: Mapped[str] = mapped_column("kind", String, nullable=False)
    """video / script"""
    filename: Mapped[str | None] = mapped_column("filename", String, nullable=True)
    status: Mapped[str] = mapped_column("status", String, nullable=False, default="ok")
    action: Mapped[str | None] = mapped_column("action", String, nullable=True)
    asset_id: Mapped[int | None] = mapped_column("asset_id", Integer, nullable=True)
    storyboard_id: Mapped[int | None] = mapped_column("storyboard_id", Integer, nullable=True)
    episode_id: Mapped[int | None] = mapped_column("episode_id", Integer, nullable=True)
    error_msg: Mapped[str | None] = mapped_column("error_msg", String, nullable=True)
    result: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)


class AssetMount(Base, TimestampMixin):
    """素材挂载历史：谁在什么时候被挂到哪个剧/集/镜，旧值是什么。"""

    __tablename__ = "asset_mounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[int] = mapped_column("asset_id", Integer, nullable=False, index=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    episode_id: Mapped[int | None] = mapped_column("episode_id", Integer, nullable=True, index=True)
    storyboard_id: Mapped[int | None] = mapped_column("storyboard_id", Integer, nullable=True)
    mount_role: Mapped[str] = mapped_column("mount_role", String, nullable=False)
    """episode_video / storyboard_video"""
    previous_url: Mapped[str | None] = mapped_column("previous_url", String, nullable=True)
    import_batch_id: Mapped[int | None] = mapped_column("import_batch_id", Integer, nullable=True)
