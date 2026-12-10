"""下载安全测试：SSRF 防护是本模块存在的理由，必须逐条锁死。

真实下载（走 https）留给端到端脚本验证；这里只测地址校验的拒绝分支，
保证「供应商返回恶意地址」不会变成「服务器替攻击者去访问内网」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters.base import ProviderError
from app.services.media_download import _validate_url, allowed_hosts


def test_default_whitelist_covers_volcengine_cdn() -> None:
    hosts = allowed_hosts()
    assert "volces.com" in hosts
    assert "byteimg.com" in hosts


@pytest.mark.parametrize(
    "url",
    [
        "http://ark.cn-beijing.volces.com/a.png",  # 非 https
        "https://127.0.0.1/secret.png",  # 内网地址
        "https://169.254.169.254/latest/meta-data/",  # 云元数据
        "https://evil.example.com/a.png",  # 非白名单
        "https://user:pwd@ark.volces.com/a.png",  # 带凭据
        "https://ark.volces.com:8443/a.png",  # 异常端口
        "https://volces.com.evil.com/a.png",  # 后缀伪装
    ],
)
def test_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(ProviderError) as exc:
        _validate_url(url)
    assert exc.value.code == "PROVIDER_MEDIA_URL"


def test_accepts_whitelisted_subdomain() -> None:
    _validate_url("https://ark.cn-beijing.volces.com/obj/a.png")
    _validate_url("https://p9.byteimg.com/a.png")


async def test_download_rejects_before_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """地址不合法时必须在发请求之前就失败（不能"先连再说"）。"""
    from app.services import media_download

    called = False

    class _Client:
        def __init__(self, *args: object, **kwargs: object) -> None:
            nonlocal called
            called = True

    monkeypatch.setattr(media_download.httpx, "AsyncClient", _Client)
    with pytest.raises(ProviderError):
        await media_download.download_media(
            "https://evil.example.com/a.png", tmp_path / "a.png", "image"
        )
    assert called is False
