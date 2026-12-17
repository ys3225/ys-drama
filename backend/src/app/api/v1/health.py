"""健康检查路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.core.ffmpeg import ffmpeg_path
from app.core.paths import storage_root
from app.core.response import ok
from app.dependencies import SessionDep, app_version
from app.services.task_queue import task_queue

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(session: SessionDep) -> dict[str, object]:
    """生产探活检查数据库、素材目录和媒体服务，不暴露内部路径。"""
    try:
        await session.execute(text("SELECT id FROM dramas LIMIT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "数据库暂不可用") from exc
    if settings.APP_ENV == "production" and (
        task_queue.closed or not storage_root().is_dir() or not ffmpeg_path()
    ):
        raise HTTPException(503, "媒体服务暂不可用")
    return ok({"status": "ok", "version": app_version()})
