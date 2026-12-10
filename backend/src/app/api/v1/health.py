"""健康检查路由。"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.response import ok
from app.dependencies import app_version

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, object]:
    """返回服务状态与版本，用于部署探活。"""
    return ok({"status": "ok", "version": app_version()})
