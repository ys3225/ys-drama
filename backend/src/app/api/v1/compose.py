"""成片合成 API：把某集已生成视频的分镜拼成带字幕的成片。

合成是本地 CPU 重编码，耗时与片长成正比，但不需要供应商轮询，因此不走近
任务队列——直接在当前请求里跑（ffmpeg 在线程池里执行，不阻塞事件循环）。
失败信息会带上 ffmpeg 的诊断尾部，便于据此定位缺素材/编码问题。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.drama import Episode
from app.services.compose import ComposeError, compose_episode

router = APIRouter(prefix="/compose", tags=["compose"])


class ComposeIn(BaseModel):
    """合成参数。"""

    attempt: int = Field(default=0, ge=0, description="输出序号；重试时递增以保留旧成片")


@router.post("/episodes/{episode_id}")
async def compose(
    session: SessionDep, episode_id: int, payload: ComposeIn | None = None
) -> dict[str, object]:
    """合成该集成片；返回成片地址、时长、段数与缺失视频的分镜号。"""
    episode = await session.get(Episode, episode_id)
    if episode is None or episode.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")

    attempt = payload.attempt if payload else 0
    try:
        result = await compose_episode(session, episode_id, attempt=attempt)
    except ComposeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    return ok(
        {
            "url": result.url,
            "relative": result.relative,
            "duration": result.duration,
            "width": result.width,
            "height": result.height,
            "segments": result.segments,
            "cues": result.cues,
            "missing_storyboards": result.missing,
        }
    )
