"""校验提示词引用的工具名与注册表完全一致。

防止 P0 事故：提示词引用了 read_episode_script，但代码里注册成 read_script，
Agent 运行时才会发现工具不存在。此测试提前在 CI 阶段拦截。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.agents.tool_registry import EXPECTED_TOOLS

# 匹配 read_xxx / save_xxx / update_xxx 形式的工具名
TOKEN_PATTERN = re.compile(r"\b(?:read|save|update)_[a-z][a-z0-9_]*\b")


def _workspace_root() -> Path:
    """定位 workspace 目录（相对本文件向上三级到 backend）。"""
    return Path(__file__).resolve().parents[2] / "workspace"


def _names_in_prompts() -> set[str]:
    """扫描 workspace 下所有 markdown，提取出现的工具名。"""
    root = _workspace_root()
    assert root.is_dir(), f"workspace 目录不存在: {root}"
    found: set[str] = set()
    for md in root.rglob("*.md"):
        found.update(TOKEN_PATTERN.findall(md.read_text(encoding="utf-8")))
    return found


def test_prompt_names_are_all_registered() -> None:
    """提示词引用的每个工具名都必须在注册表中，否则 Agent 会调用失败。"""
    missing = _names_in_prompts() - EXPECTED_TOOLS
    assert not missing, f"提示词引用了未注册的工具: {sorted(missing)}"


def test_registry_has_no_stale_names() -> None:
    """注册表不应有提示词从未引用的多余名字（避免维护漂移）。"""
    stale = EXPECTED_TOOLS - _names_in_prompts()
    assert not stale, f"注册表中存在提示词未引用的工具: {sorted(stale)}"


def test_expected_tool_count() -> None:
    """工具数量锁定为 19，新增工具需显式更新注册表与此断言。"""
    assert len(EXPECTED_TOOLS) == 19
