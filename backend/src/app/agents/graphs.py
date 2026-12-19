"""四个 Agent 的 LangGraph 编排：每个 Agent 独立一张图。

图结构（四者一致，但按 Agent 规格分别编译）：
    START → load_prompt → run_tools → validate → END

    - load_prompt: 加载 system prompt（提示词 + 技能 + 语言）
    - run_tools:   function calling 循环（由 LLMClient.chat_with_tools 驱动）
    - validate:    该 Agent 的规则校验（失败抛 AgentValidationError 回滚整次事务）

状态与运行时分离：
    LangGraph state 只保存 JSON 可序列化的工单数据（集/剧 id、语言、指令、
    目标时长、结果、已调用工具名），不塞 AsyncSession 或回调函数；数据库会话、
    模型配置、SSE 回调通过 AgentRuntime 闭包注入。这样后续接 checkpointer、
    interrupt 时状态可直接落盘。

工具循环放在单一节点而非 LangGraph ToolNode：
    参考项目与 llm_client 已实现稳定的原生 function calling 循环，保留它
    可避开 langchain-openai 与国内中转站的参数兼容问题。LangGraph 在此
    承担「阶段编排 + 状态传递」。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.prompt_loader import load_system_prompt
from app.agents.specs import AgentSpec, ValidationContext, get_agent_spec
from app.agents.tools.agent_tools import AgentTools
from app.services.ai_config import TextModelConfig
from app.services.dialogue import relative_timecodes
from app.services.llm_client import LLMClient, LLMError


class AgentState(TypedDict, total=False):
    """Agent 运行时状态（必须全部可 JSON 序列化）。"""

    episode_id: int
    drama_id: int
    lang: str
    agent_type: str
    user_instruction: str
    video_provider: str
    target_duration: int | None
    tools_def: list[dict[str, object]]
    system_prompt: str
    result_text: str
    tools_called: list[str]


@dataclass(frozen=True)
class AgentRuntime:
    """一次运行的非序列化依赖（会话、模型配置、SSE 回调）。"""

    session: AsyncSession
    config: TextModelConfig
    fallbacks: list[TextModelConfig] | None = None
    on_fallback: Callable[[str], Awaitable[None]] | None = None
    on_tool: Callable[[str, dict[str, object]], Awaitable[None]] | None = None
    on_token: Callable[[str], Awaitable[None]] | None = None


def _build_graph(spec: AgentSpec, runtime: AgentRuntime) -> Any:  # noqa: ANN401
    """为指定 Agent 规格编译一张两阶段 + 校验节点的图。"""

    async def load_prompt(state: AgentState) -> dict[str, object]:
        """加载 system prompt 节点。"""
        loaded = await load_system_prompt(
            runtime.session, state["agent_type"], state.get("lang", "zh")
        )
        return {"system_prompt": loaded.system_prompt}

    async def run_tools(state: AgentState) -> dict[str, object]:
        """function calling 循环节点。"""
        tools = AgentTools(
            runtime.session,
            state["episode_id"],
            state["drama_id"],
            agent_type=state["agent_type"],
        )
        client = LLMClient(
            runtime.config,
            fallbacks=runtime.fallbacks,
            on_fallback=runtime.on_fallback,
        )
        tools_def = state.get("tools_def") or list(spec.tools)
        allowed = {
            str(fn["name"]) for item in tools_def if isinstance((fn := item.get("function")), dict)
        }
        # 只收到模型的总结文本不能表示已保存。每个 Agent 声明的必存写工具
        # 都要真实执行；资产提取无道具时也按约定显式提交空数组。
        pending = set(spec.required_saves) & allowed
        called: list[str] = []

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
                            item["video_prompt"] = relative_timecodes(
                                prompt, elapsed, int(duration)
                            )
                        elapsed += int(duration)
                    next_shot += 1
            result = await tools.execute(name, args)
            if name.startswith(("save_", "update_")) and result.startswith("错误："):
                raise LLMError(result)
            pending.discard(name)
            called.append(name)
            return result

        messages: list[dict[str, object]] = [
            {"role": "system", "content": state["system_prompt"]},
            {"role": "user", "content": state.get("user_instruction") or "请开始处理。"},
        ]
        result = await client.chat_with_tools(
            messages,
            tools_def,
            execute,
            on_tool=runtime.on_tool,
            on_token=runtime.on_token,
        )
        if pending:
            raise LLMError("模型未完成保存，已保留原有数据。缺少 " + "、".join(sorted(pending)))
        return {"result_text": result.text, "tools_called": called}

    async def validate(state: AgentState) -> dict[str, object]:
        """Agent 专属校验节点：失败抛错由上层回滚，不写伪成功结果。"""
        await spec.validator(
            ValidationContext(
                session=runtime.session,
                agent_type=state["agent_type"],
                episode_id=state["episode_id"],
                drama_id=state["drama_id"],
                target_duration=state.get("target_duration"),
                tools_called=tuple(state.get("tools_called") or ()),
            )
        )
        return {}

    graph = StateGraph(AgentState)
    graph.add_node("load_prompt", load_prompt)
    graph.add_node("run_tools", run_tools)
    graph.add_node("validate", validate)
    graph.set_entry_point("load_prompt")
    graph.add_edge("load_prompt", "run_tools")
    graph.add_edge("run_tools", "validate")
    graph.add_edge("validate", END)
    return graph.compile()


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
    video_provider: str = "",
    target_duration: int | None = None,
) -> str:
    """运行指定 Agent，返回模型最终文本。

    AsyncSession 等运行时对象不再进入 LangGraph state，而是通过运行时闭包注入，
    保证状态本身可序列化（为 checkpoint / interrupt 做准备）。
    """
    spec = get_agent_spec(agent_type)
    runtime = AgentRuntime(session=session, config=config, fallbacks=fallbacks or [])
    graph = _build_graph(spec, runtime)
    initial: AgentState = {
        "episode_id": episode_id,
        "drama_id": drama_id,
        "lang": lang,
        "agent_type": agent_type,
        "user_instruction": user_instruction,
        "tools_def": tools_def or list(spec.tools),
        "video_provider": video_provider,
        "target_duration": target_duration,
    }
    final = await graph.ainvoke(initial)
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

    spec = get_agent_spec(agent_type)
    runtime = AgentRuntime(
        session=session,
        config=config,
        fallbacks=fallbacks or [],
        on_fallback=on_fallback,
        on_tool=on_tool,
        on_token=on_token,
    )
    graph = _build_graph(spec, runtime)
    initial: AgentState = {
        "episode_id": episode_id,
        "drama_id": drama_id,
        "lang": lang,
        "agent_type": agent_type,
        "user_instruction": user_instruction,
        "tools_def": tools_def or list(spec.tools),
        "video_provider": video_provider,
        "target_duration": target_duration,
    }
    final = await graph.ainvoke(initial)
    return str(final.get("result_text") or "")
