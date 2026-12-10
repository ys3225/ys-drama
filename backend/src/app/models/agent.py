"""Agent 绑定表：存提示词/技能相对路径，连接两个独立的 workspace 目录。"""

from __future__ import annotations

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow


class AgentBinding(Base):
    """一个 Agent 当前激活哪个 prompt 版本、加载哪些 skill 文件。

    prompt_path 示例: "prompts/script_rewriter/default.md"
    skill_paths 示例: ["skills/script-rewriter/SKILL.md"]
    两者均为 workspace 相对路径，加载前必须经 path_guard 校验。
    """

    __tablename__ = "agent_bindings"

    agent_type: Mapped[str] = mapped_column(String, primary_key=True)
    prompt_path: Mapped[str] = mapped_column(String, nullable=False)
    skill_paths: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    updated_at: Mapped[str] = mapped_column(String, default=utcnow, onupdate=utcnow, nullable=False)
