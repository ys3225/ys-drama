"""Agent 分层测试：四个独立规格、可序列化状态、校验器行为。"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.graphs import AgentState
from app.agents.specs import AGENT_SPECS, AgentValidationError, ValidationContext
from app.models.drama import Drama, Episode


def test_four_agent_specs_and_serializable_state() -> None:
    """四个 Agent 各有独立规格；state 不包含会话/回调等不可序列化对象。"""
    assert set(AGENT_SPECS) == {
        "script_rewriter",
        "extractor",
        "storyboard_breaker",
        "prompt_generator",
    }
    annotations = set(AgentState.__annotations__)
    assert not {"session", "config", "fallbacks", "on_tool", "on_token"} & annotations
    assert {"episode_id", "drama_id", "agent_type", "result_text"} <= annotations
    # 每个 Agent 的工具白名单互不相同，避免跨 Agent 工具越权
    tool_sets = {
        name: {str(item["function"]["name"]) for item in spec.tools}  # type: ignore[index]
        for name, spec in AGENT_SPECS.items()
    }
    assert tool_sets["script_rewriter"] == {"read_episode_script", "save_script"}
    assert "save_script" not in tool_sets["prompt_generator"]
    assert "save_character_final_prompt" in tool_sets["prompt_generator"]
    assert AGENT_SPECS["prompt_generator"].required_saves == frozenset()


async def test_prompt_generator_requires_at_least_one_save(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """提示词 Agent 只读不存时校验失败，提示词不被伪成功提交。"""
    async with session_factory() as session:
        drama = Drama(title="校验测试")
        session.add(drama)
        await session.flush()
        ep = Episode(drama_id=drama.id, episode_number=1, title="第一集", content="原文")
        session.add(ep)
        await session.commit()
        ctx = ValidationContext(
            session=session,
            agent_type="prompt_generator",
            episode_id=ep.id,
            drama_id=drama.id,
            target_duration=None,
            tools_called=("read_characters",),
        )
        with pytest.raises(AgentValidationError, match="未保存任何提示词"):
            await AGENT_SPECS["prompt_generator"].validator(ctx)
