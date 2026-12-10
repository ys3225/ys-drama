"""Agent 工具注册表。

设计意图：
    提示词（workspace/prompts 与 workspace/skills）中以自然语言引用工具名，
    LangGraph 侧注册的 @tool 必须使用完全相同的名字，否则运行时报「工具不存在」。

    这里维护唯一的权威名字集合，并由 tests/test_agents/test_tool_registry.py
    扫描 workspace 下的 markdown，断言两者完全一致。改名前先想清楚是改提示词还是改代码。
"""

from __future__ import annotations

# 19 个工具的权威名字，按归属 Agent 分组，便于人工核对。
EXPECTED_TOOLS: frozenset[str] = frozenset(
    {
        # script_rewriter
        "read_episode_script",
        "save_script",
        # extractor
        "read_script_for_extraction",
        "read_existing_characters",
        "read_existing_scenes",
        "read_existing_props",
        "save_dedup_characters",
        "save_dedup_scenes",
        "save_dedup_props",
        # storyboard_breaker / prompt_generator
        "read_storyboard_context",
        "save_storyboards",
        "update_storyboard",
        # prompt_generator
        "read_characters",
        "read_scenes",
        "read_props",
        "save_character_final_prompt",
        "save_character_styling_final_prompt",
        "save_scene_final_prompt",
        "save_prop_final_prompt",
    }
)
