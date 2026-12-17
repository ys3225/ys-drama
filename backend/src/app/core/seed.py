"""内置预设的幂等安装。只补缺失值，不覆盖已有配置。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.path_guard import safe_resolve
from app.core.security import encrypt_secret
from app.models.agent import AgentBinding
from app.models.config import AIServiceConfig, AIServiceProvider, StylePreset

# 火山方舟 OpenAI 兼容端点（保守默认值，实际模型 ID 由用户填写）
ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
# 智谱 BigModel OpenAI 兼容端点（免费 Flash 系列：文本/视觉/图像/视频）
ZHIPU_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
ZHIPU_FREE_TEXT = (
    "glm-4.7-flash,glm-4-flash-250414,glm-4.1v-thinking-flash,glm-4.6v-flash,glm-4v-flash"
)
ZHIPU_FREE_IMAGE = "cogview-3-flash"
ZHIPU_FREE_VIDEO = "cogvideox-flash"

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
    {
        "name": "zhipu-text",
        "display_name": "智谱 GLM（免费文本）",
        "service_type": "text",
        "provider": "zhipu",
        "default_url": ZHIPU_BASE_URL,
        "preset_models": ZHIPU_FREE_TEXT,
        "description": "OpenAI 兼容 Chat Completions，免费 Flash 模型，用于剧本改写/提取/分镜",
        "is_active": True,
    },
    {
        "name": "zhipu-image",
        "display_name": "智谱 CogView（免费生图）",
        "service_type": "image",
        "provider": "zhipu",
        "default_url": ZHIPU_BASE_URL,
        "preset_models": ZHIPU_FREE_IMAGE,
        "description": "images/generations，cogview-3-flash 免费文生图",
        "is_active": True,
    },
    {
        "name": "zhipu-video",
        "display_name": "智谱 CogVideoX（免费生视频）",
        "service_type": "video",
        "provider": "zhipu",
        "default_url": ZHIPU_BASE_URL,
        "preset_models": ZHIPU_FREE_VIDEO,
        "description": "异步 videos/generations + async-result 轮询，cogvideox-flash 免费文生视频",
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


async def seed_defaults(session: AsyncSession) -> None:
    """空库默认使用本地视频测试通道。已有视频配置时不改变其选择。"""
    for row in PROVIDERS:
        exists = await session.scalar(
            select(AIServiceProvider).where(AIServiceProvider.name == row["name"])
        )
        if exists is None:
            session.add(AIServiceProvider(**row))

    for row in STYLES:
        exists = await session.scalar(select(StylePreset).where(StylePreset.value == row["value"]))
        if exists is None:
            session.add(StylePreset(**row))

    for row in BINDINGS:
        if await session.get(AgentBinding, row["agent_type"]) is not None:
            continue
        for path in (row["prompt_path"], *row["skill_paths"]):
            if not safe_resolve(str(path)).is_file():
                raise RuntimeError(f"缺少内置提示词文件 {path}")
        session.add(AgentBinding(**row))

    if (
        await session.scalar(
            select(AIServiceConfig.id).where(AIServiceConfig.service_type == "video").limit(1)
        )
        is None
    ):
        session.add(
            AIServiceConfig(
                service_type="video",
                provider="mock",
                name="本地测试视频（免费）",
                model="mock-video",
                base_url="https://mock.invalid",
                api_key=encrypt_secret(""),
                is_default=True,
                is_active=True,
            )
        )
    await session.flush()
