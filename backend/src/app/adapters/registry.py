"""适配器注册表：按 provider 分派，新增厂商只需加一个文件 + 一行注册。

适配器都是无状态的，进程内单例即可（不含请求级上下文）。
"""

from __future__ import annotations

from typing import cast

from app.adapters.ark_media import ArkMediaAdapter
from app.adapters.base import MediaAdapter, ProviderError
from app.adapters.mock_media import MockMediaAdapter
from app.adapters.zhipu_media import ZhipuMediaAdapter

_REGISTRY: dict[str, MediaAdapter] = {
    adapter.name: adapter
    for adapter in (ArkMediaAdapter(), MockMediaAdapter(), ZhipuMediaAdapter())
}
"""provider 名（小写）→ 适配器实例。"""

DEFAULT_PROVIDER = "ark"


def available_providers() -> list[str]:
    """当前已接入的厂商名列表，用于设置页提示与错误信息。"""
    return sorted(_REGISTRY)


def get_adapter(provider: str | None) -> MediaAdapter:
    """取适配器。

    Args:
        provider: 配置里的 provider 名，空值按默认厂商处理

    Raises:
        ProviderError: 该厂商未接入
    """
    key = (provider or DEFAULT_PROVIDER).strip().lower()
    adapter = _REGISTRY.get(key)
    if adapter is None:
        supported = "、".join(available_providers())
        raise ProviderError(
            "PROVIDER_UNKNOWN", f"未接入厂商「{provider}」，当前支持：{supported}"
        )
    return cast(MediaAdapter, adapter)
