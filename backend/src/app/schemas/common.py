"""通用 Pydantic 模型：ORM 基类、分页参数与分页响应。"""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ORMModel(BaseModel):
    """允许从 SQLAlchemy 对象直接构造响应。"""

    model_config = ConfigDict(from_attributes=True)


class PageParams(BaseModel):
    """分页查询参数。"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class PageResponse(BaseModel, Generic[T]):
    """统一分页响应。"""

    items: list[T]
    total: int
    page: int
    page_size: int
