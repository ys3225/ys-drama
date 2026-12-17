"""生成任务出入参。

设计要点：
    - config_id 可选：不传则用设置页里的默认启用配置，避免前端先查一次
    - 生图的目标实体（角色/场景/道具/造型/分镜）至少给一个，由接口层校验归属
    - 出参统一脱敏：只回本地静态 URL 与供应商原始 URL，不回 Key
"""

from __future__ import annotations

from pydantic import Field

from app.schemas.common import ORMModel


class MediaSelection(ORMModel):
    """工作台传回选中配置的更新时间，防止在旧页面误用已改动的通道。"""

    config_id: int | None = None
    config_updated_at: str | None = Field(default=None, min_length=1, max_length=64)


class GenerateImageIn(MediaSelection):
    """生图请求：用其中一个目标 id 定位要回填的实体。"""

    prompt: str = Field(min_length=1, max_length=4000)
    character_id: int | None = None
    styling_id: int | None = None
    scene_id: int | None = None
    prop_id: int | None = None
    storyboard_id: int | None = None
    size: str | None = Field(
        default=None,
        description="图片尺寸，如 1728x2304、2K；不传则按目标类型取默认（人像竖版/场景横版）",
    )
    use_bound_references: bool = True
    reference_asset_ids: list[int] = Field(default_factory=list)


class GenerateVideoIn(MediaSelection):
    """生视频请求：以分镜为最小单位（方案约定）。"""

    storyboard_id: int
    prompt: str = Field(min_length=1, max_length=3500)
    duration: int = Field(default=5, ge=1, le=60)
    first_frame_asset_id: int | None = None
    use_storyboard_frame: bool = True
    reference_asset_ids: list[int] = Field(default_factory=list)
    resolution: str | None = None
    ratio: str | None = None


class RetryTaskIn(ORMModel):
    """只有人工核对过的重复付费提交，才允许清除上次的远端任务号。"""

    confirm_resubmit: bool = Field(default=False, strict=True)


class TaskOut(ORMModel):
    """任务出参。status: processing/submitting/completed/failed。"""

    id: int
    type: str | None = None
    status: str | None = None
    stage: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt: str | None = None
    drama_id: int | None = None
    storyboard_id: int | None = None
    character_id: int | None = None
    scene_id: int | None = None
    prop_id: int | None = None
    styling_id: int | None = None
    result_url: str | None = None
    local_path: str | None = None
    error_code: str | None = None
    error_msg: str | None = None
    retry_requires_confirmation: bool = False
    created_at: str
    updated_at: str | None = None
    completed_at: str | None = None


class TaskCreatedOut(ORMModel):
    """创建任务的返回：立即拿到任务行，前端据此开始轮询。"""

    task: TaskOut
    queued_channel: str
    """入队通道，形如 image:ark:1，便于排查并发与限流问题。"""
