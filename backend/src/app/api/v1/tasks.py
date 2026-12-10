"""生成任务 API：创建生图/生视频任务、查询进度、重试。

设计要点：
    - 创建即返回任务行，执行在后台队列里；前端用轮询看进度（不是 SSE，因为
      生成是长任务、断线重连后仍要能看到结果）
    - 防重复提交：同一分镜/同一目标实体已有运行中任务时直接 409，
      避免用户连点造成重复计费
    - 归属校验：目标实体必须存在，且能从它反查出 drama_id，防止跨剧集写错数据
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.registry import get_adapter
from app.config import settings
from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import Character, CharacterStyling, Prop, Scene, Storyboard
from app.models.drama import Episode
from app.models.task import SysTask
from app.repositories.task import SysTaskRepository
from app.schemas.task import GenerateImageIn, GenerateVideoIn, TaskOut
from app.services.ai_config import ConfigNotFoundError, MediaModelConfig, get_media_config
from app.services.task_queue import channel_key, task_queue
from app.services.task_runner import (
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_SUBMITTING,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])

ACTIVE = (STATUS_PROCESSING, STATUS_SUBMITTING)
IMAGE_TARGETS = ("character_id", "styling_id", "scene_id", "prop_id", "storyboard_id")
"""生图可回填的目标字段，按精度从高到低排列。"""

IMAGE_DEFAULT_SIZE = {
    "character_id": "1728x2304",
    "styling_id": "1728x2304",
    "prop_id": "2048x2048",
    "scene_id": "2K",
    "storyboard_id": "2K",
}
"""未显式指定尺寸时的默认值：人像/造型要竖版（3:4），道具要方图，场景按横版全景。

短剧资产最终要进竖屏成片，人像用默认 2K 会出 16:9 横图，裁切后人物构图全废；
参考图生图和自定义尺寸已在 seedream 4.0 上实测可用（1728x2304 回 1728x2304）。
"""


@router.get("/meta")
async def task_meta() -> dict[str, Any]:
    """能力与并发信息，供前端提示（阶段 6 部署调优时也看这个）。"""
    return ok(
        {
            "queue_enabled": settings.TASK_QUEUE_ENABLED,
            "providers": sorted({"ark", "mock"}),
            "image_concurrency": settings.IMAGE_CONCURRENCY,
            "video_concurrency": settings.VIDEO_CONCURRENCY,
            "image_channel_rpm": settings.IMAGE_CHANNEL_RPM,
            "video_channel_rpm": settings.VIDEO_CHANNEL_RPM,
            "provider_retry_max": settings.PROVIDER_RETRY_MAX,
            "recover_max_age_hours": settings.TASK_RECOVER_MAX_AGE_HOURS,
            "video_poll_ladder": [
                f"前 6 次 {settings.VIDEO_POLL_FIRST_SECONDS}s",
                f"之后 {settings.VIDEO_POLL_MID_SECONDS}s",
                f"3 分钟后 {settings.VIDEO_POLL_LATE_SECONDS}s",
            ],
            "active_workers": task_queue.running,
        }
    )


@router.post("/images", status_code=status.HTTP_201_CREATED)
async def create_image_task(payload: GenerateImageIn, session: SessionDep) -> dict[str, Any]:
    """创建生图任务。至少指定一个目标实体（角色/造型/场景/道具/分镜）。"""
    target_field, target_id = _pick_target(payload.model_dump())
    if target_field is None or target_id is None:
        raise HTTPException(
            status_code=422,
            detail="请指定生成目标：character_id / styling_id / scene_id / prop_id / storyboard_id",
        )
    repo = SysTaskRepository(session)
    if await repo.has_active_target(target_field, target_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该目标已有进行中的生成任务，请等待完成",
        )
    drama_id = await _drama_of(session, target_field, target_id)
    config = await _media_config(session, "image", payload.config_id)
    size = payload.size or IMAGE_DEFAULT_SIZE.get(target_field, "2K")
    task = SysTask(
        type="image",
        status=STATUS_PROCESSING,
        stage="queued",
        config_id=config.config_id,
        config_base_url=config.base_url,
        provider=config.provider,
        model=config.model,
        prompt=payload.prompt,
        drama_id=drama_id,
        params={
            "size": size,
            "reference_asset_ids": payload.reference_asset_ids,
            "attempt": 0,
        },
        **{target_field: target_id},
    )
    return await _enqueue(session, task)


@router.post("/videos", status_code=status.HTTP_201_CREATED)
async def create_video_task(payload: GenerateVideoIn, session: SessionDep) -> dict[str, Any]:
    """创建生视频任务。以分镜为单位（方案约定），首帧可指定已有图片资产。"""
    storyboard = await session.get(Storyboard, payload.storyboard_id)
    if storyboard is None:
        raise HTTPException(status_code=404, detail="分镜不存在")
    repo = SysTaskRepository(session)
    if await repo.has_active_task(payload.storyboard_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该分镜已有进行中的视频任务，请等待完成",
        )
    episode = await session.get(Episode, storyboard.episode_id)
    config = await _media_config(session, "video", payload.config_id)
    params: dict[str, Any] = {
        "duration": payload.duration,
        "reference_asset_ids": payload.reference_asset_ids,
        "attempt": 0,
    }
    if payload.first_frame_asset_id is not None:
        params["first_frame_asset_id"] = payload.first_frame_asset_id
    if payload.resolution:
        params["resolution"] = payload.resolution
    if payload.ratio:
        params["ratio"] = payload.ratio
    task = SysTask(
        type="video",
        status=STATUS_PROCESSING,
        stage="queued",
        config_id=config.config_id,
        config_base_url=config.base_url,
        provider=config.provider,
        model=config.model,
        prompt=payload.prompt,
        drama_id=getattr(episode, "drama_id", None),
        storyboard_id=payload.storyboard_id,
        params=params,
    )
    return await _enqueue(session, task)


@router.get("")
async def list_tasks(
    session: SessionDep,
    drama_id: int | None = Query(default=None),
    type: str | None = Query(default=None, pattern="^(image|video)$"),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """任务列表（最新在前）。"""
    repo = SysTaskRepository(session)
    rows = await repo.list_tasks(
        drama_id=drama_id, task_type=type, status=status_filter, limit=limit
    )
    return ok([TaskOut.model_validate(row) for row in rows])


@router.get("/{task_id}")
async def get_task(task_id: int, session: SessionDep) -> dict[str, Any]:
    """任务详情，前端轮询这个接口。"""
    task = await session.get(SysTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return ok(TaskOut.model_validate(task))


@router.post("/{task_id}/retry", status_code=status.HTTP_201_CREATED)
async def retry_task(task_id: int, session: SessionDep) -> dict[str, Any]:
    """重试失败任务：清掉上次的远端凭据后重新入队。

    注意：只允许 failed → 重试。processing/submitting 状态下重试会造成重复计费。
    """
    task = await session.get(SysTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != STATUS_FAILED:
        raise HTTPException(status_code=409, detail="只有失败的任务可以重试")
    params = dict(task.params or {})
    attempt = params.get("attempt")
    params["attempt"] = (attempt if isinstance(attempt, int) else 0) + 1
    task.params = params
    task.status = STATUS_PROCESSING
    task.stage = "queued"
    task.task_id = None
    task.result_url = None
    task.local_path = None
    task.poll_attempts = 0
    task.error_code = None
    task.error_msg = None
    task.completed_at = None
    await session.commit()
    await _dispatch(task)
    return ok(
        {
            "task": TaskOut.model_validate(task),
            "queued_channel": channel_key(task),
        }
    )


# ---------- 内部辅助 ----------


def _pick_target(values: dict[str, Any]) -> tuple[str | None, int | None]:
    """按精度从高到低挑一个目标；都没有则返回 (None, None)。"""
    for field in IMAGE_TARGETS:
        value = values.get(field)
        if isinstance(value, int):
            return field, value
    return None, None


MODEL_BY_FIELD: dict[str, type] = {
    "character_id": Character,
    "styling_id": CharacterStyling,
    "scene_id": Scene,
    "prop_id": Prop,
    "storyboard_id": Storyboard,
}


async def _drama_of(session: AsyncSession, field: str, row_id: int) -> int | None:
    """从目标实体反查 drama_id，顺带校验实体存在。"""
    model = MODEL_BY_FIELD[field]
    row = await session.get(model, row_id)
    if row is None:
        raise HTTPException(status_code=404, detail="生成目标不存在")
    if field == "storyboard_id":
        episode = await session.get(Episode, row.episode_id)  # type: ignore[attr-defined]
        return getattr(episode, "drama_id", None)
    return getattr(row, "drama_id", None)


async def _media_config(
    session: AsyncSession, service_type: str, config_id: int | None
) -> MediaModelConfig:
    """取媒体配置并提前校验厂商已接入，让创建时就暴露配置问题。"""
    try:
        config = await get_media_config(session, service_type, config_id)
    except ConfigNotFoundError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    get_adapter(config.provider)  # 未接入厂商会抛 ProviderError
    return config


async def _enqueue(session: AsyncSession, task: SysTask) -> dict[str, Any]:
    """入库 + 入队，返回创建结果。"""
    session.add(task)
    await session.commit()
    await session.refresh(task)
    await _dispatch(task)
    return ok(
        {
            "task": TaskOut.model_validate(task),
            "queued_channel": channel_key(task),
        }
    )


async def _dispatch(task: SysTask) -> None:
    """入队；队列关闭时任务保持 processing，重启后由 resume 接管。"""
    if not settings.TASK_QUEUE_ENABLED:
        return
    await task_queue.submit(task)
