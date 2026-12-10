"""Agent 调用出入参 + SSE 事件模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.schemas.common import ORMModel


class AgentInvokeIn(ORMModel):
    """调用 Agent 的统一请求体。

    prompt_path / skill_paths 可覆盖 agent_bindings 表的默认值；
    路径会被 core/path_guard 校验，防止目录遍历。
    """

    agent_type: Literal[
        "script_rewriter",
        "extractor",
        "storyboard_breaker",
        "prompt_generator",
    ]
    drama_id: int
    episode_id: int | None = None
    model: str | None = None
    config_id: int | None = None
    content: str | None = None
    content_lang: str = "zh"
    prompt_path: str | None = None
    skill_paths: list[str] | None = Field(default=None)


class SseEvent(ORMModel):
    """SSE 事件：node 表示节点进度，token 表示流式文本，done 表示结束。"""

    event: Literal["node", "token", "done", "error"]
    data: str
    node: str | None = None
