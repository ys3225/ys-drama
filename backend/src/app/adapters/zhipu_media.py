"""智谱 BigModel（CogView / CogVideoX）媒体适配器。

所有端点都在 base_url（https://open.bigmodel.cn/api/paas/v4）之下：
    - 生图：POST images/generations，同步返回 data[0].url
    - 生视频：POST videos/generations 返回任务 id；
              GET async-result/{id} 轮询 task_status 与 video_result[0].url

契约与火山方舟一致（见 base.MediaAdapter）：只负责「构造请求 / 解析响应」，
不发请求、不落盘、不碰数据库；网络与持久化由 task_runner 统一编排。

关键约束（踩过的坑）：
    - cogview-3-flash 的 size 是枚举（如 1024x1024、1440x720），
      不是方舟的 2K/4K 档位，这里做一次映射，缺省给 1024x1024
    - cogvideox-flash 的 prompt 上限 512 字符，duration 仅支持 5/10 秒
    - 任务状态字段是 task_status（PROCESSING/SUCCESS/FAIL），
      视频地址在 video_result[0].url，不是方舟的 content.video_url
    - 任务 id 字段是 id，轮询必须用 id 而不是 request_id
"""

from __future__ import annotations

import base64
from pathlib import Path

from app.adapters.base import (
    AdapterCall,
    MediaRequest,
    PollResult,
    ProviderError,
    SubmitResult,
)

NAME = "zhipu"

MAX_IMAGE_PROMPT = 4000
MAX_VIDEO_PROMPT = 512

IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# cogview-3-flash 官方枚举尺寸
IMAGE_SIZES = {
    "1024x1024",
    "768x1344",
    "864x1152",
    "1344x768",
    "1152x864",
    "1440x720",
    "720x1440",
}
# cogvideox-flash 官方枚举尺寸
VIDEO_SIZES = {
    "1280x720",
    "720x1280",
    "1024x1024",
    "1920x1080",
    "1080x1920",
    "2048x1080",
    "3840x2160",
}


def _image_data_url(path: Path) -> str:
    """把本地参考图编码成 data URL（图生视频的 image_url 入参）。"""
    mime = IMAGE_MIME.get(path.suffix.lower())
    if mime is None:
        raise ProviderError("PROVIDER_IMAGE_SOURCE", "参考图需为 PNG、JPEG 或 WebP 格式")
    if not path.is_file():
        raise ProviderError("PROVIDER_IMAGE_SOURCE", "参考图文件不存在，请重新提取资产")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ProviderError("PROVIDER_IMAGE_SOURCE", "参考图超过 5MB 限制")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _image_size(request: MediaRequest) -> str:
    """把方舟风格的尺寸档位映射成智谱枚举；优先用 options 里显式指定值。"""
    explicit = request.options.get("size")
    if isinstance(explicit, str) and explicit.strip().lower() in IMAGE_SIZES:
        return explicit.strip().lower()
    if request.size and request.size.lower() in IMAGE_SIZES:
        return request.size.lower()
    # 2K/1K 等方舟档位统一退到安全默认
    return "1024x1024"


def _video_size(request: MediaRequest) -> str:
    """视频尺寸：优先 options，其次默认 1280x720（智谱枚举内）。"""
    explicit = request.options.get("size")
    if isinstance(explicit, str) and explicit.strip().lower() in VIDEO_SIZES:
        return explicit.strip().lower()
    ratio = request.options.get("ratio")
    hd = str(request.options.get("resolution", "")).lower() == "1080p"
    if ratio == "9:16":
        return "1080x1920" if hd else "720x1280"
    if ratio == "1:1":
        return "1024x1024"
    return "1920x1080" if hd else "1280x720"


def _video_duration(duration: int | None) -> int:
    """智谱视频仅支持 5 / 10 秒，缺省 5 秒。"""
    if duration is None or duration <= 5:
        return 5
    return 10


class ZhipuMediaAdapter:
    """智谱 BigModel 媒体适配器（CogView-3-Flash / CogVideoX-Flash）。"""

    name = NAME
    supports_poll = True

    def build_generate_request(self, request: MediaRequest) -> AdapterCall:
        """生图 → images/generations；生视频 → videos/generations。"""
        if request.kind == "image":
            payload: dict[str, object] = {
                "model": request.model,
                "prompt": request.prompt[:MAX_IMAGE_PROMPT],
                "size": _image_size(request),
            }
            quality = request.options.get("quality")
            if isinstance(quality, str) and quality in ("hd", "standard"):
                payload["quality"] = quality
            return AdapterCall(method="POST", path="images/generations", json=payload)

        payload = {
            "model": request.model,
            "prompt": request.prompt[:MAX_VIDEO_PROMPT],
            "size": _video_size(request),
            "duration": _video_duration(request.duration),
        }
        quality = request.options.get("quality")
        if isinstance(quality, str) and quality in ("speed", "quality"):
            payload["quality"] = quality
        with_audio = request.options.get("with_audio")
        if isinstance(with_audio, bool):
            payload["with_audio"] = with_audio
        fps = request.options.get("fps")
        if isinstance(fps, int) and fps in (30, 60):
            payload["fps"] = fps
        # 有首帧时作为 image_url 传入（图生视频）；本地路径转 data URL
        first = request.first_frame or (request.references[0] if request.references else None)
        if first is not None:
            payload["image_url"] = _image_data_url(first)
        return AdapterCall(method="POST", path="videos/generations", json=payload)

    def parse_generate_response(
        self, request: MediaRequest, data: dict[str, object]
    ) -> SubmitResult:
        """生图取 data[0].url；生视频取 id。"""
        if request.kind == "image":
            url = self.extract_url(data, request)
            if url is None:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "智谱未返回图片地址")
            return SubmitResult(url=url)
        remote_id = data.get("id")
        if not isinstance(remote_id, str) or not remote_id:
            raise ProviderError("PROVIDER_BAD_RESPONSE", "智谱未返回视频任务编号")
        return SubmitResult(remote_id=remote_id)

    def build_poll_request(self, request: MediaRequest, remote_id: str) -> AdapterCall | None:
        """只有视频需要轮询。"""
        if request.kind != "video":
            return None
        return AdapterCall(method="GET", path=f"async-result/{remote_id}")

    def parse_poll_response(self, data: dict[str, object]) -> PollResult:
        """task_status: PROCESSING→pending，SUCCESS→succeeded，FAIL→failed。"""
        status = data.get("task_status")
        if status == "SUCCESS":
            url = self._video_url(data)
            if url is None:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "智谱未返回视频地址")
            return PollResult(status="succeeded", url=url)
        if status in {"PROCESSING", "PENDING", "QUEUED"}:
            return PollResult(status="pending")
        if status in {"FAIL", "FAILED", "CANCELLED", "EXPIRED"}:
            return PollResult(status="failed", error="智谱视频任务失败")
        raise ProviderError("PROVIDER_BAD_RESPONSE", "智谱返回了未知的任务状态")

    def extract_url(self, data: dict[str, object], request: MediaRequest) -> str | None:
        """图片地址在 data[0].url；视频地址在 video_result[0].url。"""
        if request.kind == "image":
            images = data.get("data")
            if isinstance(images, list) and images and isinstance(images[0], dict):
                url = images[0].get("url")
                return url if isinstance(url, str) and url else None
            return None
        return self._video_url(data)

    @staticmethod
    def _video_url(data: dict[str, object]) -> str | None:
        results = data.get("video_result")
        if isinstance(results, list) and results and isinstance(results[0], dict):
            url = results[0].get("url")
            return url if isinstance(url, str) and url else None
        return None


def map_http_error(status_code: int, body: object) -> ProviderError:
    """把智谱 HTTP 错误映射为安全中文提示（绝不回显 Key）。

    Args:
        status_code: HTTP 状态码
        body: 供应商响应体，当前仅按状态码映射，保留参数以对齐方舟签名
    """
    if status_code == 400 and isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            code = str(error.get("code", ""))
            message = str(error.get("message", "")).lower()
            fields = [name for name in ("size", "image_url", "duration", "prompt", "with_audio")
                      if name in message]
            detail = f"参数 {', '.join(fields)}" if fields else "请核对模型权限、首帧和分辨率"
            if code.isdecimal() and len(code) < 9:
                detail += f"（错误码 {code}）"
            return ProviderError("PROVIDER_REJECTED", f"智谱拒绝了请求（HTTP 400），{detail}")
    if status_code == 429:
        return ProviderError("PROVIDER_RATE_LIMIT", "请求过于频繁或免费额度并发已满，请稍后重试")
    if status_code in (401, 403):
        return ProviderError("PROVIDER_AUTH", "智谱 API Key 无效或无模型权限，请检查设置页配置")
    if status_code == 404:
        return ProviderError(
            "PROVIDER_MODEL_NOT_FOUND", "模型 ID 无效或未开通，请在智谱控制台核对后重试"
        )
    if status_code >= 500:
        return ProviderError("PROVIDER_UNAVAILABLE", "智谱服务暂时不可用，请稍后重试")
    return ProviderError("PROVIDER_REJECTED", f"智谱拒绝了请求（HTTP {status_code}）")
