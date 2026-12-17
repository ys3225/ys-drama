"""提示词/技能加载器：从 agent_bindings 读路径，加载并拼装 system prompt。

安全：所有路径经 safe_resolve 校验（resolve 后必须落在 workspace 内），
     杜绝设置页被填入 ../../etc/passwd 造成任意文件读取。

拼接顺序（对齐参考项目 buildInstructions）：
    主 prompt 全文 + 每个 skill 全文 + 目标语言指令
语言变体：<name>.<lang>.md 优先，缺失回退基础文件。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.path_guard import PathGuardError, safe_resolve
from app.models.agent import AgentBinding

_LANG_SUFFIXES = {
    "zh": "",
    "en": ".en",
    "ja": ".ja",
    "ko": ".ko",
}

# 代码内置兜底：文件缺失或路径非法时至少让 Agent 能工作（内容精简版）
_FALLBACK_PROMPTS: dict[str, str] = {
    "script_rewriter": (
        "你是资深短剧编剧兼导演，把一句话创意/小说/已有草稿打磨成精品短片剧本。"
        "调用 read_episode_script 读取原文后，落实精品短片铁律：黄金前3秒强情节开场、"
        "30秒一反转、钩子结尾（结尾不解决圆满）、情绪拉扯、强设定、短平快；"
        "动作描写须含场景氛围、光影效果、材质细节与人物情绪递进。"
        "输出格式化剧本（场景头 ## S编号 | 内景/外景 · 地点 | 时间段；对白 角色名：（表情）台词），"
        "不写镜头语言，最后调用 save_script 保存。"
    ),
    "extractor": (
        "你是制片助理，从剧本提取角色/场景/道具。先调用 read_script_for_extraction 和三个 "
        "read_existing_* 读取已有数据，去重后分别调用 save_dedup_characters / "
        "save_dedup_scenes / save_dedup_props 保存。保留剧情道具及多镜头需固定外观的物件。"
    ),
}

_LANG_INSTRUCTIONS: dict[str, str] = {
    "zh": "请用中文输出全部内容。",
    "en": "Write all content in English.",
    "ja": "すべて日本語で出力してください。",
    "ko": "모든 내용을 한국어로 작성하세요.",
}


class PromptLoadError(RuntimeError):
    """提示词加载失败。"""


@dataclass(frozen=True)
class LoadedPrompt:
    """一次加载的结果。"""

    system_prompt: str
    prompt_source: str
    skill_sources: tuple[str, ...]
    used_fallback: bool


def _read_with_language(path_str: str, lang: str) -> tuple[str, str]:
    """按语言优先级读取文件，返回 (内容, 实际使用的路径)。"""
    resolved = safe_resolve(path_str)
    suffix = _LANG_SUFFIXES.get(lang, "")
    if suffix:
        variant = resolved.with_name(f"{resolved.stem}{suffix}{resolved.suffix}")
        if variant.is_file():
            return variant.read_text(encoding="utf-8"), variant.as_posix()
    if resolved.is_file():
        return resolved.read_text(encoding="utf-8"), resolved.as_posix()
    msg = f"提示词文件不存在: {path_str}"
    raise PromptLoadError(msg)


def _strip_frontmatter(text: str) -> str:
    """去掉 YAML frontmatter（--- ... ---），只保留正文。"""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return "\n".join(lines[i + 1 :]).strip()
    return text.strip()


async def load_system_prompt(
    session: AsyncSession,
    agent_type: str,
    lang: str = "zh",
) -> LoadedPrompt:
    """组装指定 Agent 的 system prompt。

    Args:
        session: 数据库会话
        agent_type: script_rewriter / extractor / ...
        lang: 目标语言（zh/en/ja/ko）

    Raises:
        PromptLoadError: 绑定存在但文件全都不存在
    """
    binding = await session.scalar(
        select(AgentBinding).where(AgentBinding.agent_type == agent_type)
    )

    used_fallback = False
    sources: list[str] = []

    if binding is None:
        # 无绑定：用代码兜底，保证 Agent 仍可运行
        main_text = _FALLBACK_PROMPTS.get(agent_type, f"你是 {agent_type} 助手，请完成任务。")
        sources.append("builtin:fallback")
        used_fallback = True
        skill_texts: list[str] = []
    else:
        try:
            main_raw, main_src = _read_with_language(binding.prompt_path, lang)
            main_text = _strip_frontmatter(main_raw)
            sources.append(main_src)
        except (PromptLoadError, PathGuardError) as exc:
            main_text = _FALLBACK_PROMPTS.get(
                agent_type, f"你是 {agent_type} 助手，请完成任务。"
            )
            sources.append(f"builtin:fallback({exc})")
            used_fallback = True

        skill_texts = []
        for skill_path in binding.skill_paths:
            try:
                raw, src = _read_with_language(skill_path, lang)
                skill_texts.append(_strip_frontmatter(raw))
                sources.append(src)
            except (PromptLoadError, PathGuardError) as exc:
                # 单个技能缺失不影响整体，记录到来源里便于排查
                sources.append(f"missing:{skill_path}({exc})")

    parts = [main_text]
    parts.extend(skill_texts)
    lang_instruction = _LANG_INSTRUCTIONS.get(lang)
    if lang_instruction:
        parts.append(lang_instruction)

    return LoadedPrompt(
        system_prompt="\n\n".join(p for p in parts if p),
        prompt_source=sources[0] if sources else "builtin:fallback",
        skill_sources=tuple(sources[1:]),
        used_fallback=used_fallback,
    )
