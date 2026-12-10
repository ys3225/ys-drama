"""媒体适配器协议：生图/生视频的五方法契约。

设计意图（对应 PLAN 第九节第 2 条）：
    - 用 Protocol 复刻原项目 5 个抽象方法，新增厂商只需加一个文件
    - 适配器只负责「把参数翻译成 HTTP 请求」和「把响应解析成标准结构」，
      不发请求、不落盘、不碰数据库；网络与持久化统一由 task_runner 编排
    - 因为纯函数式，每个适配器都能用单元测试覆盖，不需要起 HTTP 服务
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

MediaKind = Literal["image", "video"]
PollStatus = Literal["pending", "succeeded", "failed"]
""""图片直出，视频需轮询"的能力差异由 supports_poll 表达，调用方不猜。"""


@dataclass(frozen=True)
class MediaRequest:
    """一次媒体生成的输入。

    Args:
        kind: image / video
        prompt: 生成提示词
        model: 模型 ID（来自设置页配置，绝不硬编码）
        duration: 视频时长（秒）；生图忽略
        size: 图片尺寸档位，如 "2K"；视频忽略
        first_frame: 视频首帧参考图（本地路径）
        references: 参考图列表（本地路径）
        options: 厂商特有参数透传（如 resolution / ratio / watermark）
    """

    kind: MediaKind
    prompt: str
    model: str
    duration: int | None = None
    size: str | None = None
    first_frame: Path | None = None
    references: tuple[Path, ...] = ()
    options: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AdapterCall:
    """一次 HTTP 调用描述：适配器产出，runner 负责执行。"""

    method: str
    path: str
    json: dict[str, object] | None = None


@dataclass(frozen=True)
class SubmitResult:
    """提交结果：图片直接拿 url，视频拿 remote_id 待轮询。"""

    url: str | None = None
    remote_id: str | None = None


@dataclass(frozen=True)
class PollResult:
    """轮询结果。failed 时 error 为可展示的中文提示。"""

    status: PollStatus
    url: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class AdapterCredentials:
    """调用凭据。base_url 为最终 API 根（含 /api/v3 之类前缀）。"""

    base_url: str
    api_key: str
    options: dict[str, object] = field(default_factory=dict)


class MediaAdapter(Protocol):
    """媒体供应商适配器契约（5 个方法，名字与方案逐字一致）。"""

    name: str
    supports_poll: bool

    def build_generate_request(self, request: MediaRequest) -> AdapterCall:
        """构造生成请求。Raises: ProviderError."""
        ...

    def parse_generate_response(
        self, request: MediaRequest, data: dict[str, object]
    ) -> SubmitResult:
        """解析生成响应。图片拿 url，视频拿 remote_id。Raises: ProviderError."""
        ...

    def build_poll_request(self, request: MediaRequest, remote_id: str) -> AdapterCall | None:
        """构造轮询请求；图片等无轮询能力的返回 None。"""
        ...

    def parse_poll_response(self, data: dict[str, object]) -> PollResult:
        """解析轮询响应。Raises: ProviderError."""
        ...

    def extract_url(self, data: dict[str, object], request: MediaRequest) -> str | None:
        """从任意响应体里尽力提取素材 URL（生图响应与轮询响应通用）。"""
        ...


class ProviderError(RuntimeError):
    """供应商调用失败。code 供前端/日志归类，message 已脱敏（绝不含 Key）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AdapterNotSupportedError(ProviderError):
    """该厂商不支持某种能力（如某家只做图不做视频）。"""

    def __init__(self, provider: str, kind: str) -> None:
        super().__init__(
            "PROVIDER_UNSUPPORTED",
            f"厂商 {provider} 当前未接入 {kind} 生成，请改用其他配置",
        )
