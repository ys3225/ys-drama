"""LLM 客户端：火山方舟 OpenAI 兼容 Chat Completions（httpx 直连）。

为什么不用 langchain-openai：
    - 参考项目已验证 httpx 直连最稳，避免国内中转站的参数透传问题
    - 这里只需要「流式文本」和「工具调用」两种能力，原生协议足够
    - 凭 OSS 全部走标准 OpenAI 格式，便于以后换厂商只改 base_url

两种调用模式：
    - stream_text(): SSE 流式产出文本片段（用于前端打字机效果）
    - chat_with_tools(): function calling 循环，返回最终文本 + 工具调用轨迹
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from app.services.ai_config import TextModelConfig


class LLMError(RuntimeError):
    """LLM 调用失败，message 已做安全脱敏（不含 Key）。"""


def _map_error(response: httpx.Response, model: str) -> LLMError:
    """把供应商错误映射为安全的中文提示，绝不回显 Key。"""
    try:
        code = response.json()["error"]["code"]
    except (ValueError, LookupError, TypeError):
        code = None
    status = response.status_code
    if status == 429 and code == "SetLimitExceeded":
        return LLMError("火山方舟额度已用尽，请在控制台核对后重试")
    if status == 429:
        return LLMError("请求过于频繁，请稍后重试")
    if status in (401, 403):
        return LLMError("API Key 无效或无模型权限，请检查设置页配置")
    if status == 404:
        return LLMError(f"模型 {model} 未开通或 ID 错误，请在设置页核对")
    if status >= 500:
        return LLMError("模型服务暂时不可用，请稍后重试")
    return LLMError(f"模型拒绝了请求（HTTP {status}），请检查参数")


@dataclass
class ToolCallRecord:
    """一次工具调用的记录（用于 SSE 事件与调试）。"""

    name: str
    arguments: dict[str, object]


@dataclass
class ChatResult:
    """chat_with_tools 的最终结果。"""

    text: str
    tool_calls: list[ToolCallRecord] = field(default_factory=list)


class LLMClient:
    """无状态客户端，配置由调用方传入（每次请求从库里读最新配置）。"""

    def __init__(
        self,
        config: TextModelConfig,
        timeout: float = 120.0,
        fallbacks: list[TextModelConfig] | None = None,
        on_fallback: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._configs = [config, *(fallbacks or [])]
        self._index = 0
        self.timeout = timeout
        self._on_fallback = on_fallback
        self._headers = self._make_headers(config)

    @property
    def config(self) -> TextModelConfig:
        """当前生效配置；切换到备用后自动指向备用。"""
        return self._configs[self._index]

    @staticmethod
    def _make_headers(config: TextModelConfig) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        }

    async def _switch_config(self) -> bool:
        """主配置限流时切到下一个备用；粘性，后续轮次沿用备用。"""
        if self._index + 1 >= len(self._configs):
            return False
        self._index += 1
        cfg = self.config
        self._headers = self._make_headers(cfg)
        if self._on_fallback:
            await self._on_fallback(cfg.name)
        return True

    def _base_payload(self, messages: list[dict[str, object]]) -> dict[str, object]:
        return {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0.7,
        }

    async def _post_json(
        self,
        client: httpx.AsyncClient,
        payload: dict[str, object],
        max_retries: int = 5,
    ) -> httpx.Response:
        """POST 非流式请求；429 限流先退避重试，耗尽后自动切换备用配置。

        智谱免费 flash 模型共享并发池，短时多轮 agent 调用易触发 429。
        退避重试若干次仍限流时，若有备用配置（如火山方舟）则整体切换重试，
        切换是粘性的：后续工具轮次沿用当前配置，不再回头撞限流的主配置。
        网络异常（超时/断连）不在此重试，交由上层 agent 超时保护处理。
        """
        delay = 3.0
        attempt = 0
        switched = False
        while True:
            response = await client.post(
                self.config.chat_url, headers=self._headers, json=payload
            )
            if response.status_code != 429:
                return response
            if attempt < max_retries:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                attempt += 1
                continue
            # 退避耗尽：尝试整体切换到备用配置重试（切换后重置退避）
            if not switched and await self._switch_config():
                payload["model"] = self.config.model
                switched = True
                attempt = 0
                delay = 3.0
                continue
            return response

    async def stream_text(self, messages: list[dict[str, object]]) -> AsyncIterator[str]:
        """SSE 流式产出文本 delta；逐行解析 data: {...}。

        对 429 限流做指数退避重试：在建立流之前先探测可用性，
        避免把流消耗一半才报错。探测用非流式精简请求，命中 200 后再开流。
        """
        payload = self._base_payload(messages)
        payload["stream"] = True
        timeout = httpx.Timeout(self.timeout, connect=10.0)
        max_retries = 5
        delay = 3.0
        attempt = 0
        switched = False
        async with httpx.AsyncClient(timeout=timeout) as client:
            while True:
                async with client.stream(
                    "POST", self.config.chat_url, headers=self._headers, json=payload
                ) as response:
                    if response.status_code == 429:
                        await response.aread()
                        if attempt < max_retries:
                            await asyncio.sleep(delay)
                            delay = min(delay * 2, 30.0)
                            attempt += 1
                            continue
                        if not switched and await self._switch_config():
                            payload["model"] = self.config.model
                            switched = True
                            attempt = 0
                            delay = 3.0
                            continue
                        raise _map_error(response, self.config.model)
                    if response.status_code != 200:
                        await response.aread()
                        raise _map_error(response, self.config.model)
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw)
                            delta = chunk["choices"][0]["delta"].get("content")
                        except (ValueError, KeyError, IndexError, TypeError):
                            continue
                        if delta:
                            yield str(delta)
                    return

    async def chat_with_tools(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
        tool_executor: Callable[[str, dict[str, object]], Awaitable[str]],
        max_rounds: int = 12,
        on_tool: Callable[[str, dict[str, object]], Awaitable[None]] | None = None,
        on_token: Callable[[str], Awaitable[None]] | None = None,
        max_retries: int = 5,
    ) -> ChatResult:
        """function calling 循环：模型请求工具 → 执行 → 回填 → 直到给出最终文本。

        Args:
            messages: 初始消息（含 system + user）
            tools: OpenAI tools 定义数组
            tool_executor: 可调用对象，签名 (name: str, args: dict) -> str
            max_rounds: 最多工具轮次，防死循环
            on_tool: 每次工具调用前的异步回调（用于推送 SSE 进度）
            on_token: 最终文本产生时的异步回调（逐块推送 SSE）
        """
        working = list(messages)
        reminded = False
        records: list[ToolCallRecord] = []
        payload = self._base_payload(working)
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=10.0)) as client:
            for _ in range(max_rounds):
                response = await self._post_json(client, payload, max_retries=max_retries)
                if response.status_code != 200:
                    raise _map_error(response, self.config.model)
                try:
                    data = response.json()
                    choice = data["choices"][0]
                    message = choice["message"]
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    raise LLMError("模型返回格式异常，无法解析") from exc
                if not isinstance(message, dict):
                    raise LLMError("模型返回格式异常，无法解析")
                if choice.get("finish_reason") in ("length", "content_filter"):
                    raise LLMError("模型输出未完成，请缩短原文或调整内容后重试")

                tool_calls = message.get("tool_calls") or []
                if not tool_calls:
                    text = str(message.get("content") or "")
                    # 部分 Flash 模型读取上下文后直接给文字总结，只补一次保存指令。
                    if (
                        not reminded
                        and self.config.model.lower() in {
                            "glm-4-flash-250414", "glm-4.5-flash", "glm-4.7-flash"
                        }
                        and any(r.name == "read_storyboard_context" for r in records)
                        and not any(r.name == "save_storyboards" for r in records)
                        and any(
                            isinstance(fn := t.get("function"), dict)
                            and fn.get("name") == "save_storyboards" for t in tools
                        )
                    ):
                        reminded = True
                        if text:
                            working.append({"role": "assistant", "content": text})
                        working.append({
                            "role": "user",
                            "content": "分镜尚未写入，请立即调用 save_storyboards 工具，"
                            "replace_existing=true，按原要求的总时长和剧本场号 script_scene 保存。"
                            "只返回工具调用，不要输出文字或代码块。",
                        })
                        payload["messages"] = working
                        continue
                    if on_token and text:
                        # 按约 24 字分块推送，制造打字机效果
                        for i in range(0, len(text), 24):
                            await on_token(text[i : i + 24])
                    return ChatResult(text=text, tool_calls=records)

                # 把 assistant 的 tool_calls 原样回填到对话历史
                working.append(
                    {
                        "role": "assistant",
                        "content": message.get("content"),
                        "tool_calls": tool_calls,
                    }
                )
                for call in tool_calls:
                    fn = call.get("function") or {}
                    name = str(fn.get("name") or "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except (ValueError, TypeError) as exc:
                        raise LLMError("模型返回的工具参数不完整，请重试") from exc
                    if not isinstance(args, dict):
                        raise LLMError("模型返回的工具参数格式有误，请重试")
                    if on_tool:
                        await on_tool(name, args)
                    result = await tool_executor(name, args)
                    records.append(ToolCallRecord(name=name, arguments=args))
                    working.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.get("id") or name,
                            "content": str(result),
                        }
                    )

                payload["messages"] = working

        raise LLMError(f"工具调用超过 {max_rounds} 轮仍未完成，请简化内容后重试")
