"""Agent 规格表：定义每个 Agent 独立的提示词类型、工具集、必存写工具与校验器。

拆分目的：
    - 每个 Agent 的工具白名单互不越权，提示词/工具/校验一致地绑定在规格上；
    - 校验逻辑从工具循环中抽离为独立节点，便于后续接入 checkpointer 与人工闸门；
    - 提示词名（tool_registry）与这里暴露的工具集合保持一致。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.agent_tools import (
    EXTRACTOR_TOOLS,
    PROMPT_GENERATOR_TOOLS,
    SCRIPT_REWRITER_TOOLS,
    STORYBOARD_TOOLS,
)
from app.models.drama import Episode
from app.services.continuity import review_episode


class AgentValidationError(RuntimeError):
    """Agent 产出未通过规则校验；触发整次运行事务回滚。"""


@dataclass(frozen=True)
class ValidationContext:
    """校验节点所需上下文（不进入可序列化的 LangGraph state）。"""

    session: AsyncSession
    agent_type: str
    episode_id: int
    drama_id: int
    target_duration: int | None
    tools_called: tuple[str, ...]


Validator = Callable[[ValidationContext], Awaitable[None]]


async def _validate_script_rewriter(ctx: ValidationContext) -> None:
    """剧本改写：结果必须真实落库且非空。"""
    episode = await ctx.session.get(Episode, ctx.episode_id)
    if episode is None or episode.deleted_at is not None:
        raise AgentValidationError("分集不存在")
    if not (episode.script_content or "").strip():
        raise AgentValidationError("改写结果为空，已保留原剧本")


async def _validate_extractor(ctx: ValidationContext) -> None:
    """资产提取：三个资产类别都必须显式保存（没有时提交空数组）。"""
    required = {"save_dedup_characters", "save_dedup_scenes", "save_dedup_props"}
    missing = required - set(ctx.tools_called)
    if missing:
        raise AgentValidationError(
            "模型未完成保存，已保留原有数据。缺少 " + "、".join(sorted(missing))
        )


async def _validate_storyboard_breaker(ctx: ValidationContext) -> None:
    """分镜拆解：场号/连续性规则校验 + 目标总时长必须精确命中。"""
    episode = await ctx.session.get(Episode, ctx.episode_id)
    if episode is None or episode.deleted_at is not None:
        raise AgentValidationError("分集不存在")
    review = await review_episode(ctx.session, episode, generated=True)
    target = ctx.target_duration
    if target and review.seconds != target:
        raise AgentValidationError(
            f"分镜总时长 {review.seconds} 秒与目标 {target} 秒不符，已保留旧分镜"
        )
    if review.blockers:
        raise AgentValidationError("分镜未通过检查，已保留旧分镜。" + "。".join(review.blockers))


_PROMPT_SAVE_TOOLS = frozenset(
    {
        "save_character_final_prompt",
        "save_character_styling_final_prompt",
        "save_scene_final_prompt",
        "save_prop_final_prompt",
    }
)


async def _validate_prompt_generator(ctx: ValidationContext) -> None:
    """提示词生成：本次请求至少保存一条最终提示词。"""
    episode = await ctx.session.get(Episode, ctx.episode_id)
    if episode is None or episode.deleted_at is not None:
        raise AgentValidationError("分集不存在")
    if not (_PROMPT_SAVE_TOOLS & set(ctx.tools_called)):
        raise AgentValidationError("模型未保存任何提示词，已保留原有数据")


@dataclass(frozen=True)
class AgentSpec:
    """一个 Agent 的完整静态定义。"""

    agent_type: str
    tools: tuple[dict[str, object], ...]
    required_saves: frozenset[str]
    validator: Validator


AGENT_SPECS: dict[str, AgentSpec] = {
    "script_rewriter": AgentSpec(
        agent_type="script_rewriter",
        tools=tuple(SCRIPT_REWRITER_TOOLS),
        required_saves=frozenset({"save_script"}),
        validator=_validate_script_rewriter,
    ),
    "extractor": AgentSpec(
        agent_type="extractor",
        tools=tuple(EXTRACTOR_TOOLS),
        required_saves=frozenset(
            {"save_dedup_characters", "save_dedup_scenes", "save_dedup_props"}
        ),
        validator=_validate_extractor,
    ),
    "storyboard_breaker": AgentSpec(
        agent_type="storyboard_breaker",
        tools=tuple(STORYBOARD_TOOLS),
        required_saves=frozenset({"save_storyboards"}),
        validator=_validate_storyboard_breaker,
    ),
    "prompt_generator": AgentSpec(
        agent_type="prompt_generator",
        tools=tuple(PROMPT_GENERATOR_TOOLS),
        required_saves=frozenset(),
        validator=_validate_prompt_generator,
    ),
}


def get_agent_spec(agent_type: str) -> AgentSpec:
    """按 agent_type 取规格；未知类型直接报错，避免静默用错工具集。"""
    spec = AGENT_SPECS.get(agent_type)
    if spec is None:
        raise AgentValidationError(f"未知 Agent 类型: {agent_type}")
    return spec
