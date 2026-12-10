"""FastAPI 公共依赖：数据库 session、分页参数、当前用户。

阶段 1 先保留鉴权骨架（可选启用），避免每个路由重复实现。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.database import get_db
from app.core.security import InvalidTokenError, decode_access_token

SessionDep = Annotated[AsyncSession, Depends(get_db)]
DbSession = Depends(get_db)


async def get_current_user(
    authorization: str | None = Header(default=None),
) -> str | None:
    """从 Bearer Token 解析当前用户；未带 Token 时返回 None（阶段 1 不强制鉴权）。

    后续在需要保护的路由上加 `user: str = Depends(require_user)` 即可。
    """
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization 格式应为 Bearer <token>",
        )
    try:
        return decode_access_token(token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc


async def require_user(user: str | None = Depends(get_current_user)) -> str:
    """强制鉴权依赖：未登录直接 401。"""
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要登录",
        )
    return user


def pagination(page: int = 1, page_size: int = 20) -> tuple[int, int]:
    """分页参数，page 从 1 开始，page_size 上限 100。"""
    if page < 1 or page_size < 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="分页参数必须为正整数")
    return page, min(page_size, 100)


def app_version() -> str:
    """从 settings 读取版本（与 pyproject.toml 保持一致）。"""
    return f"{settings.APP_NAME}-0.1.0"


__all__ = [
    "DbSession",
    "SessionDep",
    "app_version",
    "get_current_user",
    "get_db",
    "pagination",
    "require_user",
]
