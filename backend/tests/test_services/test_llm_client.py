"""LLMClient 限流自动切换备用的离线验证。"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.services import llm_client
from app.services.ai_config import TextModelConfig
from app.services.llm_client import LLMClient


def _config(idx: int, model: str) -> TextModelConfig:
    return TextModelConfig(
        base_url=f"https://model-{idx}.example.com/v1",
        api_key=f"key-{idx}",
        model=model,
        config_id=idx,
        name=f"模型{idx}",
    )


@pytest.mark.asyncio
async def test_switch_to_fallback_after_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """主配置持续 429，退避耗尽后切备用并拿到成功响应。"""
    calls: list[str] = []
    saved = False

    def reply(request: httpx.Request) -> httpx.Response:
        nonlocal saved
        calls.append(str(request.url))
        if "model-1" in str(request.url):
            return httpx.Response(429, json={"error": {"code": "RateLimitExceeded"}})
        if not saved:
            saved = True
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "function": {
                                            "name": "save_script",
                                            "arguments": '{"content":"备用生成"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        # 第二轮给出最终文本，结束工具循环
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "完成"}}]}
        )

    def make_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(reply), timeout=timeout)

    monkeypatch.setattr(
        llm_client, "httpx", SimpleNamespace(AsyncClient=make_client, Timeout=httpx.Timeout)
    )

    executed: list[tuple[str, dict]] = []

    async def execute(name: str, args: dict) -> str:
        executed.append((name, args))
        return "ok"

    switched: list[str] = []

    async def on_fallback(name: str) -> None:
        switched.append(name)

    client = LLMClient(
        _config(1, "primary"),
        timeout=5,
        fallbacks=[_config(2, "fallback")],
        on_fallback=on_fallback,
    )
    await client.chat_with_tools(
        [{"role": "user", "content": "hi"}],
        [
            {
                "type": "function",
                "function": {
                    "name": "save_script",
                    "parameters": {"type": "object", "properties": {"content": {"type": "string"}}},
                },
            }
        ],
        execute,
        max_retries=0,  # 主配置首次 429 即切换，避免测试里真实退避等待
    )

    assert executed == [("save_script", {"content": "备用生成"})]
    assert switched == ["模型2"]
    assert client.config.model == "fallback"
    assert any("model-2" in url for url in calls)


@pytest.mark.asyncio
async def test_no_switch_with_single_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅一个配置时不切换，429 重试耗尽后由 _map_error 映射为限流提示。"""
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": "RateLimitExceeded"}})

    def make_client(timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(reply), timeout=timeout)

    monkeypatch.setattr(
        llm_client, "httpx", SimpleNamespace(AsyncClient=make_client, Timeout=httpx.Timeout)
    )

    async def execute(name: str, args: dict) -> str:
        return "ok"

    client = LLMClient(_config(1, "primary"), timeout=5)
    with pytest.raises(llm_client.LLMError):
        await client.chat_with_tools(
            [{"role": "user", "content": "hi"}], [], execute, max_retries=0
        )
    assert client.config.model == "primary"


def test_switch_config_sticky() -> None:
    """切换后当前配置指向备用，且 headers 同步更新。"""
    import asyncio

    client = LLMClient(_config(1, "primary"), fallbacks=[_config(2, "fallback")])
    assert client.config.model == "primary"
    assert "key-1" in client._headers["Authorization"]
    assert asyncio.run(client._switch_config()) is True
    assert client.config.model == "fallback"
    assert "key-2" in client._headers["Authorization"]
    assert asyncio.run(client._switch_config()) is False
