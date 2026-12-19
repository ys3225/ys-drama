"""一集短剧的人工闸门工作流 API。

流程（从剧本到分镜定稿，生视频/导出仍走任务队列）：
    start   → 自动跑剧本改写，停在「剧本定稿」闸门
    resume  → approve 进入下一阶段；reject 带修改意见退回同一阶段重做
    依次经过：剧本定稿 → 资产确认 → 分镜定稿 → completed
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.agents.specs import AgentValidationError
from app.core.response import ok
from app.dependencies import SessionDep
from app.models.drama import Episode
from app.services.ai_config import ConfigNotFoundError
from app.services.episode_workflow import (
    WorkflowError,
    WorkflowNotFoundError,
    WorkflowOutcome,
    get_episode_workflow,
    resume_episode_workflow,
    retry_episode_workflow,
    start_episode_workflow,
)
from app.services.llm_client import LLMError

router = APIRouter(prefix="/workflows", tags=["workflows"])


class StartWorkflowIn(BaseModel):
    config_id: int | None = None
    content_lang: str = "zh"
    target_duration: int | None = Field(default=None, ge=2, le=3600)
    video_config_id: int | None = Field(
        default=None, description="可选：指定分镜时长约束所用的视频配置"
    )


class ResumeWorkflowIn(BaseModel):
    action: Literal["approve", "reject"]
    feedback: str | None = Field(
        default=None, description="reject 时的修改意见；会作为下一轮 Agent 指令附加"
    )


def _serialize(outcome: WorkflowOutcome) -> dict[str, object]:
    return {
        "thread_id": outcome.thread_id,
        "status": outcome.status,
        "stage": outcome.stage,
        "state": outcome.state,
        "interrupt": outcome.interrupt,
        "error": outcome.error,
    }


async def _episode(session: SessionDep, episode_id: int) -> Episode:
    episode = await session.get(Episode, episode_id)
    if episode is None or episode.deleted_at is not None:
        raise HTTPException(status_code=404, detail="分集不存在")
    return episode


@router.post("/episodes/{episode_id}/start")
async def start_workflow(
    episode_id: int, payload: StartWorkflowIn, session: SessionDep
) -> dict[str, object]:
    """启动一集工作流，运行到第一个人工审批闸门后返回审批载荷。"""
    episode = await _episode(session, episode_id)
    try:
        outcome = await start_episode_workflow(
            session,
            episode,
            config_id=payload.config_id,
            lang=payload.content_lang,
            target_duration=payload.target_duration,
            video_config_id=payload.video_config_id,
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AgentValidationError, ConfigNotFoundError, LLMError, WorkflowError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(_serialize(outcome))


@router.post("/episodes/{episode_id}/resume")
async def resume_workflow(
    episode_id: int, payload: ResumeWorkflowIn, session: SessionDep
) -> dict[str, object]:
    """审批当前暂停的闸门；approve 继续下一阶段，reject 带意见退回重做。"""
    await _episode(session, episode_id)
    try:
        outcome = await resume_episode_workflow(
            session,
            episode_id,
            payload.action,
            payload.feedback or "",
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AgentValidationError, ConfigNotFoundError, LLMError, WorkflowError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(_serialize(outcome))


@router.post("/episodes/{episode_id}/retry")
async def retry_workflow(episode_id: int, session: SessionDep) -> dict[str, object]:
    """重试失败的阶段；成功则停在对应闸门或完成。"""
    await _episode(session, episode_id)
    try:
        outcome = await retry_episode_workflow(session, episode_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AgentValidationError, ConfigNotFoundError, LLMError, WorkflowError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(_serialize(outcome))


@router.get("/episodes/{episode_id}")
async def workflow_state(episode_id: int, session: SessionDep) -> dict[str, object]:
    """读取该分集当前工作流状态（含待审批载荷或最终结果）。"""
    await _episode(session, episode_id)
    outcome = await get_episode_workflow(session, episode_id)
    if outcome is None:
        raise HTTPException(status_code=404, detail="该分集尚未启动工作流")
    return ok(_serialize(outcome))
