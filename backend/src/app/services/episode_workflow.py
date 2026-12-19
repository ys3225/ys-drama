"""一集短剧的 LangGraph 工作流：三阶段自动生产 + 三道人工审批闸门。

图结构：
    START → script → gate(剧本定稿) → assets → gate(资产确认)
          → storyboard → gate(分镜定稿) → END

    - 阶段节点复用四个 Agent 规格（提示词 / 工具白名单 / 规则校验）；
    - 每个闸门用 interrupt(payload) 暂停，由人工 approve / reject 决定：
      approve 进入下一阶段；reject 带反馈意见沿条件边回到同一阶段重做；
    - 连续 reject 超过上限直接终止，避免无休止重跑烧 token；
    - 检查点由 AsyncSqliteSaver 按 thread_id 持久化，进程重启后可继续审批。

视频制作与合成导出仍由 sys_task 任务队列负责，不在本图内执行；本工作流只到
“分镜定稿”，为后续付费生成提供可控入口。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graphs import run_agent
from app.agents.specs import AGENT_SPECS, AgentValidationError
from app.config import settings
from app.models.asset import (
    Character,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
    Storyboard,
)
from app.models.config import AppSetting
from app.models.drama import Episode
from app.services.ai_config import (
    ConfigNotFoundError,
    get_media_config,
    get_text_config_chain,
)
from app.services.continuity import review_episode

MAX_REJECTIONS = 3
_THREAD_KEY_PREFIX = "workflow_thread:"


class WorkflowError(RuntimeError):
    """工作流调用错误（参数/状态不合法）。"""


class WorkflowNotFoundError(WorkflowError):
    """该分集还没有启动过工作流，或运行记录不存在。"""


class WorkflowState(TypedDict, total=False):
    """工作流状态：全部为可 JSON/msgpack 序列化的数据，不含会话与回调。"""

    episode_id: int
    drama_id: int
    lang: str
    config_id: int | None
    video_provider: str
    target_duration: int | None
    stage: str
    results: dict[str, str]
    approvals: dict[str, dict[str, object]]
    feedback: dict[str, str]
    rejections: dict[str, int]


@dataclass(frozen=True)
class WorkflowOutcome:
    """一次工作流推进后的对外结果。"""

    thread_id: str
    status: Literal["awaiting_approval", "completed", "failed"]
    stage: str
    state: dict[str, object]
    interrupt: dict[str, object] | None = None
    error: str | None = None


def _clean_task_error(error: object) -> str:
    """把 LangGraph 任务错误（如 ``LLMError('xxx')``）转成可读消息。"""
    text = str(error).strip()
    match = re.match(r"^[A-Za-z_][\w.]*\((.*)\)$", text, re.DOTALL)
    if match:
        inner = match.group(1).strip()
        if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "'\"":
            inner = inner[1:-1]
        return inner or "工作流阶段执行失败"
    return text or "工作流阶段执行失败"


def _checkpoint_path() -> Path:
    path = settings.resolve_path(settings.CHECKPOINT_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _thread_key(episode_id: int) -> str:
    return f"{_THREAD_KEY_PREFIX}{episode_id}"


async def _get_thread_id(session: AsyncSession, episode_id: int) -> str | None:
    row = await session.get(AppSetting, _thread_key(episode_id))
    return row.value if row is not None and row.value else None


async def _set_thread_id(session: AsyncSession, episode_id: int, thread_id: str) -> None:
    key = _thread_key(episode_id)
    row = await session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=thread_id))
    else:
        row.value = thread_id
    await session.flush()


def _with_feedback(base: str, state: WorkflowState, stage: str) -> str:
    feedback = str((state.get("feedback") or {}).get(stage) or "").strip()
    if not feedback:
        return base
    return f"{base}\n\n上一版被人工退回，请按以下修改意见重做：{feedback}"


def _script_instruction(state: WorkflowState) -> str:
    return _with_feedback(
        "请读取当前分集的小说原文，改写为格式化短剧剧本，并调用 save_script 保存。",
        state,
        "script",
    )


def _extract_instruction(state: WorkflowState) -> str:
    return _with_feedback(
        "请读取当前分集的剧本和已有资产，提取本集角色、场景、道具，"
        "分别调用 save_dedup_characters / save_dedup_scenes / save_dedup_props 保存。",
        state,
        "assets",
    )


def _storyboard_instruction(state: WorkflowState) -> str:
    provider = str(state.get("video_provider") or "")
    duration = {
        "zhipu": "5 秒或 10 秒（只允许这两档，优先 5 秒）",
        "mock": "2-5 秒",
    }.get(provider, "4-12 秒")
    base = (
        f"请读取当前分集的剧本与资产上下文，按叙事节拍拆解为 {duration}的分镜段落，"
        "按 script_scenes 场号依序完整覆盖，每镜用 script_scene 写原场号数字，从第 1 镜连续编号。"
        "并调用 save_storyboards 保存整集分镜（第一批带 replace_existing: true）。"
    )
    target = state.get("target_duration")
    if target:
        base += f"所有镜头的 duration 总和必须严格等于 {target} 秒。"
    if provider == "zhipu":
        base += (
            "每个 video_prompt 最多 512 个字符，用具体外观和动作保持连续性。"
            "每个5秒分镜只写一个【镜头1】，对应一行以0-5秒开头的video_prompt。"
            "下一镜时间从0重新开始，不得使用整集累计时间。"
        )
    return _with_feedback(base, state, "storyboard")


async def _gate_payload(
    session: AsyncSession, state: WorkflowState, stage: str, label: str
) -> dict[str, object]:
    """构造人工审批载荷：摘要 + 可检查内容，便于前端展示审批卡片。"""
    payload: dict[str, object] = {
        "stage": stage,
        "label": label,
        "episode_id": state["episode_id"],
        "options": ["approve", "reject"],
    }
    result_text = str((state.get("results") or {}).get(stage) or "")
    if result_text:
        payload["result_preview"] = result_text[:500]

    if stage == "script":
        episode = await session.get(Episode, state["episode_id"])
        script = (episode.script_content or episode.content or "") if episode else ""
        payload["summary"] = f"剧本共 {len(script)} 字"
        payload["preview"] = script[:1000]
        return payload

    if stage == "assets":
        episode_id = state["episode_id"]
        char_count = await session.scalar(
            select(func.count())
            .select_from(EpisodeCharacter)
            .where(EpisodeCharacter.episode_id == episode_id)
        )
        scene_count = await session.scalar(
            select(func.count())
            .select_from(EpisodeScene)
            .where(EpisodeScene.episode_id == episode_id)
        )
        prop_count = await session.scalar(
            select(func.count())
            .select_from(EpisodeProp)
            .where(EpisodeProp.episode_id == episode_id)
        )
        names = {
            "characters": list(
                await session.scalars(
                    select(Character.name)
                    .join(EpisodeCharacter, EpisodeCharacter.character_id == Character.id)
                    .where(EpisodeCharacter.episode_id == episode_id)
                    .order_by(Character.id)
                )
            ),
            "scenes": list(
                await session.scalars(
                    select(Scene.location)
                    .join(EpisodeScene, EpisodeScene.scene_id == Scene.id)
                    .where(EpisodeScene.episode_id == episode_id)
                    .order_by(Scene.id)
                )
            ),
            "props": list(
                await session.scalars(
                    select(Prop.name)
                    .join(EpisodeProp, EpisodeProp.prop_id == Prop.id)
                    .where(EpisodeProp.episode_id == episode_id)
                    .order_by(Prop.id)
                )
            ),
        }
        payload["summary"] = (
            f"角色 {char_count or 0} 个 / 场景 {scene_count or 0} 个 / 道具 {prop_count or 0} 个"
        )
        payload["names"] = names
        return payload

    boards = list(
        await session.scalars(
            select(Storyboard)
            .where(
                Storyboard.episode_id == state["episode_id"],
                Storyboard.deleted_at.is_(None),
            )
            .order_by(Storyboard.storyboard_number, Storyboard.id)
        )
    )
    total_seconds = sum(b.duration or 0 for b in boards)
    payload["summary"] = f"共 {len(boards)} 镜，总时长 {total_seconds} 秒"
    payload["shots"] = [
        {
            "storyboard_id": b.id,
            "shot_number": b.storyboard_number,
            "title": b.title,
            "script_scene": b.script_scene,
            "duration": b.duration,
        }
        for b in boards[:80]
    ]
    episode = await session.get(Episode, state["episode_id"])
    if episode is not None:
        review = await review_episode(session, episode, generated=False)
        payload["warnings"] = review.warnings[:30]
    return payload


def _build_workflow(session: AsyncSession, checkpointer: Any) -> Any:  # noqa: ANN401
    """构建并编译带人工闸门的工作流图。"""

    async def run_stage(
        state: WorkflowState, stage: str, agent_type: str, instruction: str
    ) -> dict[str, object]:
        """跑一个 Agent 阶段并把产出写入 results；失败回滚本阶段写入。"""
        try:
            config, fallbacks = await get_text_config_chain(session, "text", state.get("config_id"))
            spec = AGENT_SPECS[agent_type]
            text = await run_agent(
                session=session,
                episode_id=state["episode_id"],
                drama_id=state["drama_id"],
                config=config,
                agent_type=agent_type,
                tools_def=list(spec.tools),
                user_instruction=instruction,
                lang=state.get("lang", "zh"),
                fallbacks=fallbacks,
                video_provider=str(state.get("video_provider") or ""),
                target_duration=state.get("target_duration"),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        results = dict(state.get("results") or {})
        results[stage] = text
        return {"stage": stage, "results": results}

    async def script_stage(state: WorkflowState) -> dict[str, object]:
        return await run_stage(state, "script", "script_rewriter", _script_instruction(state))

    async def assets_stage(state: WorkflowState) -> dict[str, object]:
        return await run_stage(state, "assets", "extractor", _extract_instruction(state))

    async def storyboard_stage(state: WorkflowState) -> dict[str, object]:
        return await run_stage(
            state, "storyboard", "storyboard_breaker", _storyboard_instruction(state)
        )

    def make_gate(stage: str, label: str, next_stage: str) -> Any:  # noqa: ANN401
        async def gate(state: WorkflowState) -> dict[str, object]:
            payload = await _gate_payload(session, state, stage, label)
            raw = interrupt(payload)
            decision = raw if isinstance(raw, dict) else {"action": str(raw)}
            action = str(decision.get("action") or "").strip().lower()
            if action not in {"approve", "reject"}:
                raise AgentValidationError("审批操作无效：action 只能是 approve 或 reject")
            feedback = str(decision.get("feedback") or "").strip()
            rejections = dict(state.get("rejections") or {})
            if action == "reject":
                rejections[stage] = rejections.get(stage, 0) + 1
                if rejections[stage] > MAX_REJECTIONS:
                    raise AgentValidationError(
                        f"{label}连续退回超过 {MAX_REJECTIONS} 次，已终止工作流"
                    )
            approvals = dict(state.get("approvals") or {})
            approvals[stage] = {"action": action, "feedback": feedback}
            feedback_map = dict(state.get("feedback") or {})
            feedback_map[stage] = feedback
            return {
                "approvals": approvals,
                "feedback": feedback_map,
                "rejections": rejections,
                "stage": stage if action == "reject" else next_stage,
            }

        return gate

    def route_gate(stage: str, stage_node: str, next_node: str) -> Any:  # noqa: ANN401
        def route(state: WorkflowState) -> str:
            decision = (state.get("approvals") or {}).get(stage) or {}
            if str(decision.get("action") or "") == "reject":
                return stage_node
            return next_node

        return route

    builder = StateGraph(WorkflowState)
    builder.add_node("script", script_stage)
    builder.add_node("script_gate", make_gate("script", "剧本定稿", "assets"))
    builder.add_node("assets", assets_stage)
    builder.add_node("assets_gate", make_gate("assets", "资产确认", "storyboard"))
    builder.add_node("storyboard", storyboard_stage)
    builder.add_node("storyboard_gate", make_gate("storyboard", "分镜定稿", "done"))

    builder.add_edge(START, "script")
    builder.add_edge("script", "script_gate")
    builder.add_conditional_edges(
        "script_gate",
        route_gate("script", "script", "assets"),
        {"script": "script", "assets": "assets"},
    )
    builder.add_edge("assets", "assets_gate")
    builder.add_conditional_edges(
        "assets_gate",
        route_gate("assets", "assets", "storyboard"),
        {"assets": "assets", "storyboard": "storyboard"},
    )
    builder.add_edge("storyboard", "storyboard_gate")
    builder.add_conditional_edges(
        "storyboard_gate",
        route_gate("storyboard", "storyboard", END),
        {"storyboard": "storyboard", END: END},
    )
    return builder.compile(checkpointer=checkpointer)


def _outcome_from_result(result: dict[str, Any], thread_id: str) -> WorkflowOutcome:
    interrupts = result.get("__interrupt__") or []
    state = {k: v for k, v in result.items() if k != "__interrupt__"}
    if interrupts:
        first = interrupts[0]
        value = getattr(first, "value", first)
        payload = value if isinstance(value, dict) else {"value": value}
        stage = str(payload.get("stage") or state.get("stage") or "")
        return WorkflowOutcome(
            thread_id=thread_id,
            status="awaiting_approval",
            stage=stage,
            state=state,
            interrupt=payload,
        )
    stage = str(state.get("stage") or "done")
    return WorkflowOutcome(
        thread_id=thread_id,
        status="completed",
        stage="done" if stage == "done" else stage,
        state=state,
        interrupt=None,
    )


async def _invoke(
    session: AsyncSession,
    thread_id: str,
    payload: WorkflowState | Command,
) -> WorkflowOutcome:
    async with AsyncSqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        graph = _build_workflow(session, checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        result = await graph.ainvoke(payload, config=config)
        return _outcome_from_result(dict(result), thread_id)


async def _resolve_video_provider(
    session: AsyncSession, episode: Episode, video_config_id: int | None
) -> str:
    video_id = video_config_id if video_config_id is not None else episode.video_config_id
    if video_id is None:
        try:
            video = await get_media_config(session, "video", None)
        except ConfigNotFoundError:
            return ""
        return video.provider
    video = await get_media_config(session, "video", video_id)
    return video.provider


async def start_episode_workflow(
    session: AsyncSession,
    episode: Episode,
    *,
    config_id: int | None = None,
    lang: str = "zh",
    target_duration: int | None = None,
    video_config_id: int | None = None,
) -> WorkflowOutcome:
    """启动一集的新工作流，运行到第一个需要人工审批的闸门后返回。"""
    if episode.deleted_at is not None:
        raise WorkflowNotFoundError("分集不存在")
    video_provider = await _resolve_video_provider(session, episode, video_config_id)
    thread_id = f"episode:{episode.id}:{uuid.uuid4().hex[:12]}"
    await _set_thread_id(session, episode.id, thread_id)
    # 先提交线程映射：若首阶段失败，检查点仍可按 thread_id 查到并重试
    await session.commit()
    initial: WorkflowState = {
        "episode_id": episode.id,
        "drama_id": episode.drama_id,
        "lang": lang,
        "config_id": config_id,
        "video_provider": video_provider,
        "target_duration": target_duration,
        "stage": "script",
        "results": {},
        "approvals": {},
        "feedback": {},
        "rejections": {},
    }
    return await _invoke(session, thread_id, initial)


async def resume_episode_workflow(
    session: AsyncSession,
    episode_id: int,
    action: str,
    feedback: str = "",
) -> WorkflowOutcome:
    """对当前暂停的闸门做审批并继续推进工作流。"""
    if action not in {"approve", "reject"}:
        raise WorkflowError("action 只能是 approve 或 reject")
    thread_id = await _get_thread_id(session, episode_id)
    if not thread_id:
        raise WorkflowNotFoundError("该分集尚未启动工作流")
    return await _invoke(
        session,
        thread_id,
        Command(resume={"action": action, "feedback": feedback}),
    )


async def retry_episode_workflow(session: AsyncSession, episode_id: int) -> WorkflowOutcome:
    """重试失败的阶段：仅当检查点存在失败任务时，从该节点继续执行。"""
    thread_id = await _get_thread_id(session, episode_id)
    if not thread_id:
        raise WorkflowNotFoundError("该分集尚未启动工作流")
    config = {"configurable": {"thread_id": thread_id}}
    async with AsyncSqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        graph = _build_workflow(session, checkpointer)
        snapshot = await graph.aget_state(config)
        if snapshot is None or not snapshot.values:
            raise WorkflowNotFoundError("该分集尚未启动工作流")
        if not any(task.error for task in snapshot.tasks):
            raise WorkflowError("当前没有失败的阶段可重试")
        result = await graph.ainvoke(None, config=config)
        return _outcome_from_result(dict(result), thread_id)


async def get_episode_workflow(session: AsyncSession, episode_id: int) -> WorkflowOutcome | None:
    """读取当前工作流的检查点状态；没有运行记录返回 None。"""
    thread_id = await _get_thread_id(session, episode_id)
    if not thread_id:
        return None
    async with AsyncSqliteSaver.from_conn_string(str(_checkpoint_path())) as checkpointer:
        graph = _build_workflow(session, checkpointer)
        snapshot = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        if snapshot is None or not snapshot.values:
            return None
        state = dict(snapshot.values)
        pending = [item for task in snapshot.tasks for item in task.interrupts]
        if pending:
            value = getattr(pending[0], "value", pending[0])
            payload = value if isinstance(value, dict) else {"value": value}
            stage = str(payload.get("stage") or state.get("stage") or "")
            return WorkflowOutcome(
                thread_id=thread_id,
                status="awaiting_approval",
                stage=stage,
                state=state,
                interrupt=payload,
            )
        errors = [_clean_task_error(task.error) for task in snapshot.tasks if task.error]
        if errors:
            # 阶段节点抛错后任务停在 checkpoint 中，必须显式报告失败而不是 completed
            return WorkflowOutcome(
                thread_id=thread_id,
                status="failed",
                stage=str(state.get("stage") or ""),
                state=state,
                interrupt=None,
                error="；".join(errors),
            )
        return WorkflowOutcome(
            thread_id=thread_id,
            status="completed",
            stage="done",
            state=state,
            interrupt=None,
        )
