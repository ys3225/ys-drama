"""AI 配置读取：从配置表取启用的文本配置，解密 Key 供 LLM 客户端使用。

设计要点：
    - 优先级：is_default 的配置 > priority 最大的 > 最先创建
    - 只取 is_active=True 的配置，全部失效时抛明确异常而非静默用占位符
    - api_key 在此解密，解密失败（密钥被篡改/SECRET_KEY 变更）给出可操作提示
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import InvalidTokenError, decrypt_secret
from app.models.config import AIServiceConfig


@dataclass(frozen=True)
class TextModelConfig:
    """文本模型的可调用配置（Key 已解密为明文，仅存在于内存）。"""

    base_url: str
    api_key: str
    model: str
    config_id: int
    name: str
    endpoint: str | None = None

    @property
    def chat_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"


@dataclass(frozen=True)
class MediaModelConfig:
    """图片/视频模型的可调用配置。

    provider 决定走哪个适配器；options 是厂商特有参数（如 resolution/ratio），
    从配置表的 settings 字段（JSON 文本）解析出来，解析失败按空字典处理。
    """

    base_url: str
    api_key: str
    model: str
    config_id: int
    name: str
    service_type: str
    provider: str
    options: dict[str, object] = field(default_factory=dict)
    updated_at: str = ""


class ConfigNotFoundError(RuntimeError):
    """没有可用的启用配置。"""


def validate_service_url(url: str) -> None:
    """部署时仅允许向明确获准的 HTTPS 服务发送业务数据。"""
    try:
        target = urlsplit(url)
        port = target.port
    except ValueError as exc:
        raise ConfigNotFoundError("服务地址无效") from exc
    if (
        not target.hostname
        or target.scheme not in {"http", "https"}
        or target.username is not None
        or target.query
        or target.fragment
        or "\\" in url
    ):
        raise ConfigNotFoundError("请填写不含凭据和查询参数的服务地址")
    if settings.APP_ENV == "production":
        allowed = {item.strip().lower() for item in settings.PROVIDER_HOSTS.split(",")}
        if target.scheme != "https" or port not in (None, 443) or target.hostname not in allowed:
            raise ConfigNotFoundError("仅允许使用 PROVIDER_HOSTS 中获准的 HTTPS 服务")


async def _pick(session: AsyncSession, service_type: str, config_id: int | None) -> AIServiceConfig:
    """选出一条启用的配置：指定 id 优先，否则默认 → priority → 先创建。"""
    stmt = select(AIServiceConfig).where(
        AIServiceConfig.service_type == service_type,
        AIServiceConfig.is_active.is_(True),
    )
    if config_id is not None:
        stmt = stmt.where(AIServiceConfig.id == config_id)

    rows = list((await session.execute(stmt)).scalars().all())
    if not rows:
        msg = f"没有可用的 {service_type} 配置，请先在设置页添加并启用"
        raise ConfigNotFoundError(msg)

    chosen = sorted(
        rows,
        key=lambda r: (bool(r.is_default), r.priority or 0, -(r.id or 0)),
        reverse=True,
    )[0]
    if not chosen.model:
        msg = f"配置「{chosen.name}」未填写模型 ID，无法调用"
        raise ConfigNotFoundError(msg)
    if service_type == "text" or chosen.provider != "mock":
        validate_service_url(chosen.base_url)
    return chosen


def _decrypt_key(row: AIServiceConfig) -> str:
    """解密 Key；失败时给出可操作提示（通常是 SECRET_KEY 变更导致）。"""
    if row.service_type in ("image", "video") and row.provider == "mock":
        return ""
    try:
        return decrypt_secret(row.api_key)
    except InvalidTokenError as exc:
        msg = f"配置「{row.name}」的 API Key 解密失败，请重新填写（可能 SECRET_KEY 已变更）"
        raise ConfigNotFoundError(msg) from exc


def _parse_options(raw: str | None) -> dict[str, object]:
    """配置表 settings 字段存 JSON 文本；解析失败不阻断调用，按无额外参数处理。"""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def get_text_config(
    session: AsyncSession,
    service_type: str = "text",
    config_id: int | None = None,
) -> TextModelConfig:
    """取一条可用的文本配置。

    Args:
        session: 数据库会话
        service_type: 配置类型（默认 text）
        config_id: 若指定则取该条（仍必须是 active），否则自动选默认

    Raises:
        ConfigNotFoundError: 没有 active 配置，或指定 id 不存在
    """
    row = await _pick(session, service_type, config_id)
    return TextModelConfig(
        base_url=row.base_url,
        api_key=_decrypt_key(row),
        model=row.model or "",
        config_id=row.id,
        name=row.name,
        endpoint=row.endpoint,
    )


async def get_text_config_chain(
    session: AsyncSession,
    service_type: str = "text",
    config_id: int | None = None,
) -> tuple[TextModelConfig, list[TextModelConfig]]:
    """取主文本配置 + 限流时可自动切换的备用配置链。

    仅当调用方未显式指定 config_id 时才构建备用链：用户点名某模型时，
    切换到别的模型违背其意图。备用按 priority 降序排列（火山通常优先于
    持续限流的智谱），跳过未填模型与 mock，Key 在此一并解密。
    """
    primary = await get_text_config(session, service_type, config_id)
    if config_id is not None:
        return primary, []

    stmt = select(AIServiceConfig).where(
        AIServiceConfig.service_type == service_type,
        AIServiceConfig.is_active.is_(True),
        AIServiceConfig.id != primary.config_id,
    )
    rows = list((await session.execute(stmt)).scalars().all())
    rows.sort(key=lambda r: (r.priority or 0, -(r.id or 0)), reverse=True)

    fallbacks: list[TextModelConfig] = []
    for row in rows:
        if not row.model or row.provider == "mock":
            continue
        validate_service_url(row.base_url)
        fallbacks.append(
            TextModelConfig(
                base_url=row.base_url,
                api_key=_decrypt_key(row),
                model=row.model,
                config_id=row.id,
                name=row.name,
                endpoint=row.endpoint,
            )
        )
    return primary, fallbacks


async def get_media_config(
    session: AsyncSession,
    service_type: str,
    config_id: int | None = None,
) -> MediaModelConfig:
    """取一条可用的图片/视频配置。

    Args:
        session: 数据库会话
        service_type: image 或 video
        config_id: 指定配置时传，否则按默认优先级选

    Raises:
        ConfigNotFoundError: 没有可用配置
    """
    row = await _pick(session, service_type, config_id)
    return MediaModelConfig(
        base_url=row.base_url,
        api_key=_decrypt_key(row),
        model=row.model or "",
        config_id=row.id,
        name=row.name,
        service_type=service_type,
        provider=(row.provider or "ark").strip().lower(),
        options=_parse_options(row.settings),
        updated_at=row.updated_at,
    )
