"""ORM 基类与通用 mixin。

时间戳沿用原项目约定：text 列存 ISO 字符串，避免 SQLite 时区语义歧义。
软删除用 deleted_at，由 repositories 层统一过滤，禁止各处手写 WHERE。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> str:
    """统一时间格式：ISO 8601 UTC。"""
    return datetime.now(UTC).isoformat()


class Base(DeclarativeBase):
    """所有 ORM 模型的声明基类。"""


class TimestampMixin:
    """创建/更新时间戳。"""

    created_at: Mapped[str] = mapped_column(default=utcnow, nullable=False)
    updated_at: Mapped[str] = mapped_column(default=utcnow, onupdate=utcnow, nullable=False)


class SoftDeleteMixin:
    """软删除标记；None 表示未删除。"""

    deleted_at: Mapped[str | None] = mapped_column(default=None, nullable=True)
