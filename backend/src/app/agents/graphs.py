"""两个 Agent 的 LangGraph 编排：剧本改写 + 资产提取。

图结构（两者一致）：
    START → load_prompt → run_tools → END

    - load_prompt: 加载 system prompt（提示词+技能+语言）
    - run_tools:   function calling 循环（由 LLMClient.chat_with_tools 驱动）

工具循环放在单一节点而非 LangGraph ToolNode：
    参考项目与 llm_client 已实现稳定的原生 function calling 循环，保留它
    可避开 langchain-openai 与国内中转站的参数兼容问题。LangGraph 在此
    承担「阶段编排 + 状态传递」，符合方案分层。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.prompt_loader import load_system_prompt
from app.agents.tools.agent_tools import AgentTools
from app.models.drama import Episode
from app.services.ai_config import TextModelConfig
from app.services.continuity import review_episode
from app.services.dialogue import relative_timecodes
from app.services.llm_client import LLMClient, LLMError


class AgentState(TypedDict, total=False):
    """Agent 运行时状态。"""

    session: AsyncSession
    episode_id: int
    drama_id: int
    config: TextModelConfig
    fallbacks: list[TextModelConfig]
    on_fallback: Any
    lang: str
    agent_type: str
    user_instruction: str
    video_provider: str
    target_duration: int | None
    tools_def: list[dict[str, object]]
    system_prompt: str
    result_text: str
    error: str
    on_tool: Any
    on_token: Any


async def _load_prompt(state: AgentState) -> dict[str, object]:
    """加载 system prompt 节点。"""
    loaded = await load_system_prompt(
        state["session"], state["agent_type"], state.get("lang", "zh")
    )
    return {"system_prompt": loaded.system_prompt}


async def _run_tools(state: AgentState) -> dict[str, object]:
    """function calling 循环节点。"""
    tools = AgentTools(state["session"], state["episode_id"], state["drama_id"])
    client = LLMClient(
        state["config"],
        fallbacks=state.get("fallbacks"),
        on_fallback=state.get("on_fallback"),
    )
    allowed = {
        str(fn["name"])
        for item in state["tools_def"]
        if isinstance((fn := item.get("function")), dict)
    }
    # 只收到模型的总结文本不能表示已保存。每种声明的保存工具都要实际执行，
    # 资产提取无道具时也按工作区约定显式提交空数组。
    pending = {name for name in allowed if name.startswith("save_")}

    next_shot = 1
    elapsed = 0

    async def execute(name: str, args: dict[str, object]) -> str:
        """限定当前 Agent 的工具集，任一写操作失败均回滚整次执行。"""
        nonlocal next_shot, elapsed
        if name not in allowed:
            raise LLMError("模型请求了当前流程未提供的工具，请重试")
        if name == "save_script":
            content = args.get("content") or args.get("script_content")
            if not isinstance(content, str) or not content.strip():
                raise LLMError("改写结果为空，已保留原剧本")
        if name.startswith("save_dedup_"):
            key = name.removeprefix("save_dedup_")
            if not isinstance(args.get(key, args.get("items")), list):
                raise LLMError("模型返回的资产列表格式有误，请重试")
        if name == "save_storyboards":
            if (args.get("replace_existing") is True) != (next_shot == 1):
                raise LLMError("分镜批次覆盖标记错误，已保留旧分镜")
            batch = args.get("storyboards")
            if not isinstance(batch, list) or not batch:
                raise LLMError("分镜批次为空，已保留旧分镜")
            for item in batch:
                if not isinstance(item, dict) or str(item.get("shot_number")) != str(next_shot):
                    raise LLMError(f"分镜编号应连续递增，预期第 {next_shot} 镜，已保留旧分镜")
                provider = state.get("video_provider")
                duration = str(item.get("duration"))
                if provider == "zhipu" and (
                    duration not in {"5", "10"} or len(str(item.get("video_prompt"))) > 512
                ):
                    raise LLMError(f"第 {next_shot} 镜不符合智谱时长或提示词限制，已保留旧分镜")
                if provider == "ark" and duration not in {str(i) for i in range(4, 13)}:
                    raise LLMError(f"第 {next_shot} 镜超出方舟 4 至 12 秒范围，已保留旧分镜")
                if provider == "mock" and duration not in {"2", "3", "4", "5"}:
                    raise LLMError(f"第 {next_shot} 镜超出测试模型时长范围，已保留旧分镜")
                if duration.isdecimal() and len(duration) <= 4:
                    prompt = item.get("video_prompt")
                    if isinstance(prompt, str):
                        item["video_prompt"] = relative_timecodes(prompt, elapsed, int(duration))
                    elapsed += int(duration)
                next_shot += 1
        result = await tools.execute(name, args)
        if name.startswith(("save_", "update_")) and result.startswith("错误："):
            raise LLMError(result)
        pending.discard(name)
        return result

    messages: list[dict[str, object]] = [
        {"role": "system", "content": state["system_prompt"]},
        {"role": "user", "content": state.get("user_instruction") or "请开始处理。"},
    ]
    result = await client.chat_with_tools(
        messages,
        state["tools_def"],
        execute,
        on_tool=state.get("on_tool"),
        on_token=state.get("on_token"),
    )
    if pending:
        raise LLMError("模型未完成保存，已保留原有数据。缺少 " + "、".join(sorted(pending)))
    if state["agent_type"] == "storyboard_breaker":
        episode = await state["session"].get(Episode, state["episode_id"])
        if episode is None:
            raise LLMError("分集不存在")
        review = await review_episode(state["session"], episode, generated=True)
        target = state.get("target_duration")
        if target and review.seconds != target:
            raise LLMError(f"分镜总时长 {review.seconds} 秒与目标 {target} 秒不符，已保留旧分镜")
        if review.blockers:
            raise LLMError("分镜未通过检查，已保留旧分镜。" + "。".join(review.blockers))
    return {"result_text": result.text}


def _build_graph() -> Any:  # noqa: ANN401 - LangGraph 编译图类型随版本变化，用 Any 兼容
    """构建两阶段图（两个 Agent 共用结构，差异由 state 驱动）。"""
    graph = StateGraph(AgentState)
    graph.add_node("load_prompt", _load_prompt)
    graph.add_node("run_tools", _run_tools)
    graph.set_entry_point("load_prompt")
    graph.add_edge("load_prompt", "run_tools")
    graph.add_edge("run_tools", END)
    return graph.compile()


agent_graph = _build_graph()


async def run_agent(
    session: AsyncSession,
    episode_id: int,
    drama_id: int,
    config: TextModelConfig,
    agent_type: str,
    tools_def: list[dict[str, object]],
    user_instruction: str,
    lang: str = "zh",
    fallbacks: list[TextModelConfig] | None = None,
) -> str:
    """运行指定 Agent，返回模型最终文本。

    把 AsyncSession 等对象塞进 LangGraph state（TypedDict 声明为对象类型），
    这里用 dict 传递以绕开 pydantic 对 state 的序列化约束。
    """
    initial: dict[str, Any] = {
        "session": session,
        "episode_id": episode_id,
        "drama_id": drama_id,
        "config": config,
        "fallbacks": fallbacks or [],
        "lang": lang,
        "agent_type": agent_type,
        "user_instruction": user_instruction,
        "tools_def": tools_def,
    }
    final = await agent_graph.ainvoke(initial)  # type: ignore[arg-type]
    return str(final.get("result_text") or "")


async def run_agent_stream(
    session: AsyncSession,
    episode_id: int,
    drama_id: int,
    config: TextModelConfig,
    agent_type: str,
    tools_def: list[dict[str, object]],
    user_instruction: str,
    emit: Callable[[str, str], Awaitable[None]],
    lang: str = "zh",
    fallbacks: list[TextModelConfig] | None = None,
    on_fallback: Callable[[str], Awaitable[None]] | None = None,
    video_provider: str = "",
    target_duration: int | None = None,
) -> str:
    """带事件推送地运行 Agent。

    emit(event, data) 由调用方提供，用于把 node/token 事件写入 SSE 队列。
    返回模型最终文本。
    """

    async def on_tool(name: str, args: dict[str, object]) -> None:
        await emit("node", f"调用工具 {name}")

    async def on_token(text: str) -> None:
        await emit("token", text)

    initial: dict[str, Any] = {
        "session": session,
        "episode_id": episode_id,
        "drama_id": drama_id,
        "config": config,
        "fallbacks": fallbacks or [],
        "on_fallback": on_fallback,
        "video_provider": video_provider,
        "target_duration": target_duration,
        "lang": lang,
        "agent_type": agent_type,
        "user_instruction": user_instruction,
        "tools_def": tools_def,
        "on_tool": on_tool,
        "on_token": on_token,
    }
    final = await agent_graph.ainvoke(initial)  # type: ignore[arg-type]
    return str(final.get("result_text") or "")
