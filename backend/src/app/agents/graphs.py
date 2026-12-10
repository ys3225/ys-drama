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
from app.services.ai_config import TextModelConfig
from app.services.llm_client import LLMClient


class AgentState(TypedDict, total=False):
    """Agent 运行时状态。"""

    session: AsyncSession
    episode_id: int
    drama_id: int
    config: TextModelConfig
    lang: str
    agent_type: str
    user_instruction: str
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
    client = LLMClient(state["config"])
    messages: list[dict[str, object]] = [
        {"role": "system", "content": state["system_prompt"]},
        {"role": "user", "content": state.get("user_instruction") or "请开始处理。"},
    ]
    result = await client.chat_with_tools(
        messages,
        state["tools_def"],
        tools.execute,
        on_tool=state.get("on_tool"),
        on_token=state.get("on_token"),
    )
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
        "lang": lang,
        "agent_type": agent_type,
        "user_instruction": user_instruction,
        "tools_def": tools_def,
        "on_tool": on_tool,
        "on_token": on_token,
    }
    final = await agent_graph.ainvoke(initial)  # type: ignore[arg-type]
    return str(final.get("result_text") or "")
