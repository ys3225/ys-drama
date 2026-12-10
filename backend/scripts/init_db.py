"""初始化种子数据：厂商预设、风格预设、Agent 路径绑定。

设计原则（对齐参考项目 12_PROVIDER_SPEC.md）：
    - 不硬编码模型 ID / Endpoint ID，preset_models 留空由用户在设置页填写
    - 只预置保守的官方 base_url，接入时按实际开通产品核实
    - 全流程幂等：重复执行不产生重复行，也不覆盖用户已修改的数据

用法：
    uv run python scripts/init_db.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import select  # noqa: E402

from app.core.database import AsyncSessionLocal, init_db  # noqa: E402
from app.core.path_guard import PathGuardError, safe_resolve  # noqa: E402
from app.models.agent import AgentBinding  # noqa: E402
from app.models.config import AIServiceProvider, StylePreset  # noqa: E402

# 火山方舟 OpenAI 兼容端点（保守默认值，实际模型 ID 由用户填写）
ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"

PROVIDERS: tuple[dict[str, object], ...] = (
    {
        "name": "ark",
        "display_name": "火山方舟（豆包）",
        "service_type": "text",
        "provider": "ark",
        "default_url": ARK_BASE_URL,
        "preset_models": "",
        "description": "OpenAI 兼容 Chat Completions，用于剧本改写/资产提取/分镜拆解",
        "is_active": True,
    },
    {
        "name": "ark-image",
        "display_name": "火山方舟（生图）",
        "service_type": "image",
        "provider": "ark",
        "default_url": ARK_BASE_URL,
        "preset_models": "",
        "description": "images/generations 端点，模型 ID 与 2K 参数按账号开通情况配置",
        "is_active": True,
    },
    {
        "name": "ark-video",
        "display_name": "火山方舟（Seedance 生视频）",
        "service_type": "video",
        "provider": "ark",
        "default_url": ARK_BASE_URL,
        "preset_models": "",
        "description": "异步 contents/generations/tasks，支持首帧参考图",
        "is_active": True,
    },
)

STYLES: tuple[dict[str, object], ...] = (
    {
        "name": "3D 动画",
        "value": "3d",
        "prompt": "3D 动画风格，柔和光影，精致建模",
        "sort_order": 0,
    },
    {
        "name": "写实电影",
        "value": "cinematic",
        "prompt": "电影级写实风格，真实光影，浅景深",
        "sort_order": 1,
    },
    {
        "name": "日系动漫",
        "value": "anime",
        "prompt": "日系动漫风格，赛璐璐上色，清晰线条",
        "sort_order": 2,
    },
    {
        "name": "国风水墨",
        "value": "ink",
        "prompt": "中国风水墨风格，留白意境，淡彩晕染",
        "sort_order": 3,
    },
)

# 4 个 Agent 的提示词/技能路径，指向已迁移的 workspace 中文基础版
BINDINGS: tuple[dict[str, object], ...] = (
    {
        "agent_type": "script_rewriter",
        "prompt_path": "prompts/script_rewriter.md",
        "skill_paths": ["skills/script-rewriter/SKILL.md"],
    },
    {
        "agent_type": "extractor",
        "prompt_path": "prompts/extractor.md",
        "skill_paths": ["skills/extractor/SKILL.md"],
    },
    {
        "agent_type": "storyboard_breaker",
        "prompt_path": "prompts/storyboard_breaker.md",
        "skill_paths": ["skills/storyboard-breaker/SKILL.md"],
    },
    {
        "agent_type": "prompt_generator",
        "prompt_path": "prompts/prompt_generator.md",
        "skill_paths": [
            "skills/prompt-generator/character-prompt/SKILL.md",
            "skills/prompt-generator/scene-prompt/SKILL.md",
            "skills/prompt-generator/prop-prompt/SKILL.md",
            "skills/prompt-generator/video-prompt/SKILL.md",
        ],
    },
)


async def seed() -> None:
    """写入全部种子数据（幂等）。"""
    await init_db()
    async with AsyncSessionLocal() as session:
        # 厂商预设：按 name 判重
        for row in PROVIDERS:
            exists = await session.scalar(
                select(AIServiceProvider).where(AIServiceProvider.name == row["name"])
            )
            if exists is None:
                session.add(AIServiceProvider(**row))

        # 风格预设：按 value 判重
        for row in STYLES:
            exists = await session.scalar(
                select(StylePreset).where(StylePreset.value == row["value"])
            )
            if exists is None:
                session.add(StylePreset(**row))

        # Agent 绑定：按 agent_type 判重，且校验路径合法
        for row in BINDINGS:
            try:
                safe_resolve(str(row["prompt_path"]))
                for path in row["skill_paths"]:
                    safe_resolve(str(path))
            except PathGuardError as exc:
                msg = f"种子路径非法，跳过 {row['agent_type']}: {exc}"
                print(f"[WARN] {msg}")
                continue
            exists = await session.scalar(
                select(AgentBinding).where(AgentBinding.agent_type == row["agent_type"])
            )
            if exists is None:
                session.add(AgentBinding(**row))

        await session.commit()
        print("[OK] 种子数据已就绪（厂商 3 / 风格 4 / Agent 绑定 4）")


if __name__ == "__main__":
    asyncio.run(seed())
