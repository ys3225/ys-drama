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
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.ark_media import MAX_VIDEO_DURATION, MIN_VIDEO_DURATION
from app.adapters.base import ProviderError
from app.adapters.registry import available_providers, get_adapter
from app.adapters.zhipu_media import MAX_VIDEO_PROMPT
from app.config import settings
from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import Character, CharacterStyling, Prop, Scene, Storyboard
from app.models.drama import Drama, Episode
from app.models.task import Asset, SysTask
from app.repositories.task import SysTaskRepository
from app.schemas.task import GenerateImageIn, GenerateVideoIn, RetryTaskIn, TaskOut
from app.services.ai_config import ConfigNotFoundError, MediaModelConfig, get_media_config
from app.services.reference_assets import resolve_storyboard_assets
from app.services.task_queue import channel_key, task_queue
from app.services.task_runner import (
    STATUS_FAILED,
    STATUS_PROCESSING,
    media_duration,
    media_options,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])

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
            "queue_max_active": settings.TASK_QUEUE_MAX_ACTIVE,
            "providers": available_providers(),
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
    await _reserve(repo)
    if await repo.has_active_target(target_field, target_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该目标已有进行中的生成任务，请等待完成",
        )
    drama_id = await _drama_of(session, target_field, target_id)
    config = await _media_config(session, "image", payload.config_id, payload.config_updated_at)
    size = payload.size or IMAGE_DEFAULT_SIZE.get(target_field, "2K")

    # 分镜生图且调用方没有显式指定参考图时，自动注入该镜头绑定的角色定妆照 /
    # 场景空镜 / 道具白底图。这是跨镜头一致性的关键：模型拿到形象锚点后照着画，
    # 而不是只凭提示词文字重新想象角色（那样每镜都会是一张新脸）。
    # 显式传了 reference_asset_ids 时不覆盖，保留人工覆盖能力。
    reference_asset_ids = list(payload.reference_asset_ids)
    if target_field == "storyboard_id" and payload.use_bound_references and not reference_asset_ids:
        board = await session.get(Storyboard, target_id)
        if board is not None and not board.deleted_at:
            reference_asset_ids = await resolve_storyboard_assets(session, board, drama_id)

    if target_field == "storyboard_id":
        drama = await session.get(Drama, drama_id)
        if drama and not payload.size:
            sizes = (
                {"9:16": "768x1344", "16:9": "1344x768", "1:1": "1024x1024"}
                if config.provider == "zhipu"
                else {"9:16": "1440x2560", "16:9": "2560x1440", "1:1": "2048x2048"}
            )
            size = sizes.get(drama.aspect_ratio or "", size)
    if config.provider == "zhipu" and reference_asset_ids:
        raise HTTPException(422, "当前智谱生图通道不支持参考图，请改用支持参考图的生图模型")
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
            "reference_asset_ids": reference_asset_ids,
            "options": media_options(config.options, {}),
            "attempt": 0,
        },
        **{target_field: target_id},
    )
    return await _enqueue(session, task)


@router.post("/videos", status_code=status.HTTP_201_CREATED)
async def create_video_task(payload: GenerateVideoIn, session: SessionDep) -> dict[str, Any]:
    """创建生视频任务。以分镜为单位（方案约定），首帧可指定已有图片资产。"""
    repo = SysTaskRepository(session)
    await _reserve(repo)
    storyboard = await session.get(Storyboard, payload.storyboard_id)
    if storyboard is None or storyboard.deleted_at:
        raise HTTPException(status_code=404, detail="分镜不存在")
    if await repo.has_active_task(payload.storyboard_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该分镜已有进行中的视频任务，请等待完成",
        )
    episode = await _active_episode(session, storyboard.episode_id)
    cfg_id = payload.config_id if payload.config_id is not None else episode.video_config_id
    config = await _media_config(session, "video", cfg_id, payload.config_updated_at)
    duration = payload.duration
    if "duration" not in payload.model_fields_set:
        configured = media_duration(config.options, {})
        if configured is not None:
            duration = configured
    first = payload.first_frame_asset_id
    if (config.provider != "mock" and payload.use_storyboard_frame
            and first is None and not payload.reference_asset_ids):
        if storyboard.status == "needs_frame":
            raise HTTPException(422, "分镜资产或首帧描述已变化，请重制首帧或手动选择参考")
        if storyboard.composed_image:
            first = await session.scalar(
                select(Asset.id).where(
                    Asset.drama_id == episode.drama_id, Asset.type == "image",
                    Asset.url == storyboard.composed_image, Asset.local_path.is_not(None),
                    Asset.deleted_at.is_(None),
                ).order_by(Asset.id.desc()).limit(1)
            )
            if first is None:
                raise HTTPException(422, "分镜首帧已失效，请重新生成或手动选择")
    if config.provider == "zhipu":
        if duration not in (5, 10):
            raise HTTPException(status_code=422, detail="智谱视频只支持 5 秒或 10 秒，请调整分镜")
        if len(payload.prompt) > MAX_VIDEO_PROMPT:
            raise HTTPException(status_code=422, detail="智谱视频提示词超过 512 字符，请精简或拆分")
        if len(payload.reference_asset_ids) + int(first is not None) > 1:
            raise HTTPException(status_code=422, detail="当前智谱通道只支持一张首帧或参考图")
    if config.provider == "ark" and not MIN_VIDEO_DURATION <= duration <= MAX_VIDEO_DURATION:
        raise HTTPException(
            status_code=422,
            detail=f"当前方舟通道单镜时长需为 {MIN_VIDEO_DURATION} 至 {MAX_VIDEO_DURATION} 秒，"
            "请修改时长或拆分镜头",
        )
    params: dict[str, Any] = {
        "duration": duration,
        "options": media_options(config.options, {}),
        "reference_asset_ids": payload.reference_asset_ids,
        "attempt": 0,
    }
    if first is not None:
        params["first_frame_asset_id"] = first
    if payload.resolution:
        params["resolution"] = payload.resolution
    if payload.ratio:
        params["ratio"] = payload.ratio
    elif not config.options.get("ratio"):
        drama = await session.get(Drama, episode.drama_id)
        if drama and drama.aspect_ratio:
            params["ratio"] = drama.aspect_ratio
    task = SysTask(
        type="video",
        status=STATUS_PROCESSING,
        stage="queued",
        config_id=config.config_id,
        config_base_url=config.base_url,
        provider=config.provider,
        model=config.model,
        prompt=payload.prompt,
        drama_id=episode.drama_id,
        storyboard_id=payload.storyboard_id,
        params=params,
    )
    return await _enqueue(session, task)


@router.get("")
async def list_tasks(
    session: SessionDep,
    drama_id: int | None = Query(default=None),
    episode_id: int | None = Query(default=None),
    include_active: bool = Query(default=False),
    type: str | None = Query(default=None, pattern="^(image|video)$"),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    before_id: int | None = Query(default=None, ge=1),
) -> dict[str, Any]:
    """任务列表（最新在前）。"""
    repo = SysTaskRepository(session)
    rows = await repo.list_tasks(
        drama_id=drama_id,
        episode_id=episode_id,
        include_active=include_active,
        before_id=before_id,
        task_type=type,
        status=status_filter,
        limit=limit,
    )
    return ok([_task_out(row) for row in rows])


@router.get("/{task_id}")
async def get_task(task_id: int, session: SessionDep) -> dict[str, Any]:
    """任务详情，前端轮询这个接口。"""
    task = await session.get(SysTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return ok(_task_out(task))


@router.post("/{task_id}/retry", status_code=status.HTTP_201_CREATED)
async def retry_task(
    task_id: int, session: SessionDep, payload: RetryTaskIn | None = None
) -> dict[str, Any]:
    """失败后优先续下载或续轮询，需要新的付费提交时强制用户确认。"""
    repo = SysTaskRepository(session)
    await _reserve(repo)
    task = await session.get(SysTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status != STATUS_FAILED:
        raise HTTPException(status_code=409, detail="只有失败的任务可以重试")
    target = _task_target(task)
    if target:
        if await repo.has_active_target(*target):
            raise HTTPException(status_code=409, detail="该目标已有进行中的生成任务，请等待完成")
        if await _drama_of(session, *target) != task.drama_id:
            raise HTTPException(status_code=409, detail="生成目标所属项目已变化")
        if task.storyboard_id:
            board = await session.get(Storyboard, task.storyboard_id)
            version = (task.params or {}).get("target_version")
            if version and (not board or board.updated_at != version):
                raise HTTPException(status_code=409, detail="分镜已修改，请从当前分镜重新生成")
    params = dict(task.params or {})
    requires_confirmation = _requires_confirmation(task)
    if not (task.result_url or task.task_id) or requires_confirmation:
        await _check_capacity(repo)
    if requires_confirmation:
        if not payload or not payload.confirm_resubmit:
            raise HTTPException(
                status_code=409,
                detail="重新提交可能再次计费，请先核对供应商任务记录并确认。",
            )
        if task.task_id:
            params["previous_remote_id"] = task.task_id
        task.task_id = None
        task.result_url = None
        task.poll_attempts = 0
    attempt = params.get("attempt")
    params["attempt"] = (attempt if isinstance(attempt, int) else 0) + 1
    task.params = params
    task.status = STATUS_PROCESSING
    task.stage = "queued"
    task.local_path = None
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


def _task_target(task: SysTask) -> tuple[str, int] | None:
    """以视频的分镜、图片的具体目标为单位去重。"""
    fields = ("storyboard_id",) if task.type == "video" else IMAGE_TARGETS
    for field in fields:
        value = getattr(task, field)
        if isinstance(value, int):
            return field, value
    return None


def _requires_confirmation(task: SysTask) -> bool:
    """非 mock 任务如果无法续跑，重提可能另行计费。"""
    if task.status != STATUS_FAILED or task.provider == "mock":
        return False
    if task.result_url:
        return False
    return not task.task_id or task.error_code in {"PROVIDER_VIDEO_FAILED", "QUOTA_EXCEEDED"}


def _task_out(task: SysTask) -> TaskOut:
    """附上操作要求，前端无需猜测远端状态。"""
    output = TaskOut.model_validate(task)
    output.retry_requires_confirmation = _requires_confirmation(task)
    return output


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


async def _active_episode(session: AsyncSession, episode_id: int) -> Episode:
    """拒绝给已删除的作品创建新任务。"""
    episode = await session.get(Episode, episode_id)
    if episode is None or episode.deleted_at:
        raise HTTPException(status_code=404, detail="分集不存在")
    drama = await session.get(Drama, episode.drama_id)
    if drama is None or drama.deleted_at:
        raise HTTPException(status_code=404, detail="剧集不存在")
    return episode


async def _drama_of(session: AsyncSession, field: str, row_id: int) -> int:
    """从目标实体反查 drama_id，顺带校验实体存在。"""
    model = MODEL_BY_FIELD[field]
    row = await session.get(model, row_id)
    if row is None or row.deleted_at:
        raise HTTPException(status_code=404, detail="生成目标不存在")
    if field == "storyboard_id":
        episode = await _active_episode(session, row.episode_id)
        return episode.drama_id
    drama = await session.get(Drama, row.drama_id)
    if drama is None or drama.deleted_at:
        raise HTTPException(status_code=404, detail="剧集不存在")
    return drama.id


async def _media_config(
    session: AsyncSession, service_type: str, config_id: int | None, expected_version: str | None
) -> MediaModelConfig:
    """取媒体配置并提前校验厂商已接入，让创建时就暴露配置问题。"""
    try:
        config = await get_media_config(session, service_type, config_id)
        get_adapter(config.provider)
    except (ConfigNotFoundError, ProviderError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if expected_version is not None and expected_version != config.updated_at:
        raise HTTPException(409, "模型配置已变更，未提交任务。请刷新页面并重新确认模型和费用")
    return config


async def _enqueue(session: AsyncSession, task: SysTask) -> dict[str, Any]:
    """入库 + 入队，返回创建结果。"""
    await _check_capacity(SysTaskRepository(session))
    params = task.params or {}
    refs = set(params.get("reference_asset_ids") or [])
    if params.get("first_frame_asset_id") is not None:
        refs.add(params["first_frame_asset_id"])
    if refs:
        available = await session.scalars(
            select(Asset.id).where(
                Asset.id.in_(refs),
                Asset.drama_id == task.drama_id,
                Asset.type == "image",
                Asset.local_path.is_not(None),
                Asset.deleted_at.is_(None),
            )
        )
        if set(available) != refs:
            raise HTTPException(status_code=422, detail="请使用当前剧集的有效图片作为参考")
    if task.storyboard_id:
        board = await session.get(Storyboard, task.storyboard_id)
        if board is None or board.deleted_at:
            raise HTTPException(status_code=404, detail="分镜不存在")
        task.params = {**(task.params or {}), "target_version": board.updated_at}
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


async def _reserve(repo: SysTaskRepository) -> None:
    """SQLite 写锁超时尚未受理任务，明确提示稍后再试。"""
    try:
        await repo.begin_reservation()
    except OperationalError as exc:
        if "locked" not in str(exc.orig).lower():
            raise
        raise HTTPException(status_code=503, detail="数据库繁忙，任务未提交，请稍后再试") from exc


async def _check_capacity(repo: SysTaskRepository) -> None:
    """在查重事务中限制新提交数量，允许既有远端任务继续轮询或下载。"""
    limit = settings.TASK_QUEUE_MAX_ACTIVE
    if limit > 0 and await repo.active_count() >= limit:
        raise HTTPException(status_code=429, detail="生成队列已满，请待已有任务完成后再试")


async def _dispatch(task: SysTask) -> None:
    """入队；队列关闭时任务保持 processing，重启后由 resume 接管。"""
    if not settings.TASK_QUEUE_ENABLED:
        return
    await task_queue.submit(task)
