"""媒体下载：只信任供应商 CDN，带大小上限，落盘原子化。

为什么这么严（SSRF 与磁盘保护）：
    - 下载地址由供应商响应决定，理论上可被投毒指向内网或超大盘
    - 因此限定 https + 无 userinfo + 端口 443 + 域名后缀白名单
    - 边下边计数，超限立即中断，不把大文件写满磁盘
    - 先写 .part 再原子替换，避免中断留下半个可用文件被误认成有效素材
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.adapters.base import ProviderError
from app.config import MEDIA_HOST_SUFFIXES, settings

CHUNK_SIZE = 256 * 1024


def allowed_hosts() -> tuple[str, ...]:
    """信任的素材域名后缀 = 内置列表 + 环境变量追加项。

    独立成函数而不是常量，方便测试注入，也让"为什么放开了某域名"可追溯。
    """
    extra = tuple(
        item.strip().lower()
        for item in settings.MEDIA_EXTRA_HOSTS.split(",")
        if item.strip()
    )
    return MEDIA_HOST_SUFFIXES + extra


def _validate_url(url: str) -> None:
    """校验下载地址；不合法抛 ProviderError（不泄露完整 URL）。"""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise ProviderError("PROVIDER_MEDIA_URL", "供应商返回了非 HTTPS 的素材地址")
    if parsed.username or parsed.password:
        raise ProviderError("PROVIDER_MEDIA_URL", "供应商返回了带凭据的素材地址")
    if parsed.port not in (None, 443):
        raise ProviderError("PROVIDER_MEDIA_URL", "供应商返回了异常端口的素材地址")
    if not any(
        host == suffix or host.endswith(f".{suffix}") for suffix in allowed_hosts()
    ):
        raise ProviderError(
            "PROVIDER_MEDIA_URL",
            "供应商返回了不在信任列表内的素材域名，已阻止下载",
        )


async def download_media(url: str, destination: Path, kind: str = "image") -> int:
    """流式下载到 destination，返回字节数。

    Args:
        url: 供应商素材地址
        destination: 目标文件绝对路径
        kind: image/video，仅用于错误文案

    Raises:
        ProviderError: 地址不合法、下载失败、超限或空文件
    """
    _validate_url(url)
    limit = settings.MEDIA_DOWNLOAD_MAX_BYTES
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".part")
    size = 0
    label = "图片" if kind == "image" else "视频"
    try:
        # 独立 client：绝不复用带 Authorization 的 API 客户端，避免把 Key 发给 CDN
        async with httpx.AsyncClient(  # noqa: SIM117 - stream 依赖 client，无法合并
            timeout=httpx.Timeout(120.0, connect=10.0), follow_redirects=False
        ) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                with temp.open("wb") as stream:
                    async for chunk in response.aiter_bytes(CHUNK_SIZE):
                        size += len(chunk)
                        if size > limit:
                            raise ProviderError(
                                "PROVIDER_MEDIA_SIZE",
                                f"{label}超过 {limit // (1024 * 1024)}MB 下载上限",
                            )
                        stream.write(chunk)
    except httpx.HTTPStatusError as exc:
        temp.unlink(missing_ok=True)
        raise ProviderError(
            "PROVIDER_DOWNLOAD", f"{label}下载失败（HTTP {exc.response.status_code}）"
        ) from exc
    except httpx.HTTPError as exc:
        temp.unlink(missing_ok=True)
        raise ProviderError("PROVIDER_DOWNLOAD", f"{label}下载失败，请重试") from exc
    except ProviderError:
        temp.unlink(missing_ok=True)
        raise
    if size == 0:
        temp.unlink(missing_ok=True)
        raise ProviderError("PROVIDER_MEDIA_EMPTY", f"供应商返回的{label}为空")
    temp.replace(destination)
    return size
