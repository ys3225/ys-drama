"""统一响应封装：所有 API 返回 {code, message, data} 结构。

code = 0 表示成功，非 0 表示业务错误；HTTP 状态码仍由 FastAPI 语义决定。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ResponseModel(BaseModel):
    """统一响应模型，供 FastAPI response_model 使用。"""

    code: int = 0
    message: str = "ok"
    data: object = None


class PageData(BaseModel):
    """分页数据载体。"""

    items: list[object] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


def now() -> str:
    """当前 UTC 时间的 ISO 字符串（与数据库时间格式统一）。"""
    return datetime.now(UTC).isoformat()


def ok(data: T, message: str = "ok") -> dict[str, object]:
    """构造成功响应。"""
    return {"code": 0, "message": message, "data": data}


def fail(code: int, message: str, data: T | None = None) -> dict[str, object]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": data}
