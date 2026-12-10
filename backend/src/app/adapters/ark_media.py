"""火山方舟（Ark）媒体适配器：生图直出 URL，生视频走异步任务 + 轮询。

契约来源：
    - 生图：参考项目 backend/app/providers/media.py（已在生产验证过）
    - 生视频：方舟官方示例（参数以 `--resolution 1080p --duration 5` 的形式
      写在 content 的 text 里，body 只认 model 与 content 两个字段）
本文件只保留「构造请求 / 解析响应」两件事，网络由 runner 统一执行。

关键约束（踩过的坑）：
    - 生图接口 images/generations 支持 reference 图（image 字段，data URL 数组）
    - 生视频接口 contents/generations/tasks 只接受 content 数组，
      参考图必须带 role：首帧 first_frame、参考图 reference_image
    - **视频参数有两套写法，取决于模型代际**：
      Seedance 1.x 把 `--resolution 1080p --duration 5` 这类开关写在 content 的 text 里；
      Seedance 2.x（2.0/2.5）改成 body 顶层字段。写错一套，参数会被当成提示词文本
      忽略掉（不报错，静默出默片/默认时长），所以用配置项 `param_style` 显式选择。
    - 2.x 文档硬约束：带首帧/尾帧时 `ratio` 必须是 adaptive，传 16:9 会被
      InvalidParameter.TaskTypeConstraint 拒掉
    - 视频 duration 官方限制 4~12 秒（2.x 可到 30），这里钳制到保守区间
    - 提示词长度：图 4000、视频 3500（含开关参数），超长截断而不是报错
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

NAME = "ark"

# 参考图大小与格式限制（与供应商侧一致）
MAX_IMAGE_BYTES = 18 * 1024 * 1024
IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
MAX_IMAGE_PROMPT = 4000
MAX_VIDEO_PROMPT = 3500
MIN_VIDEO_DURATION = 4
MAX_VIDEO_DURATION = 12


def _image_data_url(path: Path) -> str:
    """把本地参考图编码成 data URL；不合法时抛 ProviderError 而不是静默丢图。"""
    mime = IMAGE_MIME.get(path.suffix.lower())
    if mime is None:
        raise ProviderError(
            "PROVIDER_IMAGE_SOURCE", "参考图需为 PNG、JPEG 或 WebP 格式"
        )
    if not path.is_file():
        raise ProviderError("PROVIDER_IMAGE_SOURCE", "参考图文件不存在，请重新提取资产")
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ProviderError("PROVIDER_IMAGE_SOURCE", "参考图超过 18MB 限制")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _video_duration(duration: int | None) -> int:
    """钳制到供应商允许区间，缺省给 5 秒。"""
    if duration is None:
        return 5
    return max(MIN_VIDEO_DURATION, min(MAX_VIDEO_DURATION, duration))


def _video_flags(duration: int | None, options: dict[str, object]) -> list[str]:
    """Seedance 1.x 写法：把视频参数拼成命令行开关，附在提示词末尾。

    Args:
        duration: 期望时长（秒），会被钳制到 4~12
        options: 来自配置表 settings 的厂商参数，识别 resolution / ratio /
            camerafixed / watermark

    Returns:
        形如 ``["--resolution 720p", "--duration 5", "--watermark false"]``
        的开关列表，调用方拼在提示词后面。
    """
    flags: list[str] = []
    resolution = options.get("resolution")
    if isinstance(resolution, str) and resolution.strip():
        flags.append(f"--resolution {resolution.strip()}")
    flags.append(f"--duration {_video_duration(duration)}")
    ratio = options.get("ratio")
    if isinstance(ratio, str) and ratio.strip():
        flags.append(f"--ratio {ratio.strip()}")
    camerafixed = options.get("camerafixed")
    if isinstance(camerafixed, bool):
        flags.append(f"--camerafixed {'true' if camerafixed else 'false'}")
    watermark = options.get("watermark")
    flags.append(f"--watermark {'true' if watermark is True else 'false'}")
    return flags


def _video_body(duration: int | None, options: dict[str, object]) -> dict[str, object]:
    """Seedance 2.x 写法：视频参数作为请求体顶层字段。

    只输出真正设置过的键（resolution/ratio/camerafixed/generate_audio 都是可选的），
    duration 与 watermark 始终显式给出，避免依赖厂商默认值（2.x 的 duration
    默认是 -1，由模型自选，和我们按分镜时长合成的前提冲突）。
    """
    body: dict[str, object] = {
        "duration": _video_duration(duration),
        "watermark": options.get("watermark") is True,
    }
    resolution = options.get("resolution")
    if isinstance(resolution, str) and resolution.strip():
        body["resolution"] = resolution.strip()
    ratio = options.get("ratio")
    if isinstance(ratio, str) and ratio.strip():
        body["ratio"] = ratio.strip()
    for key in ("camerafixed", "generate_audio"):
        value = options.get(key)
        if isinstance(value, bool):
            body[key] = value
    return body


def _param_style(options: dict[str, object], model: str) -> str:
    """决定视频参数写在哪里：text 开关（1.x）还是 body 字段（2.x）。

    默认按模型名判断——Seedance 1.x 只认 text 里的 `--分辨率/--时长` 开关，
    2.x 只认 body 顶层字段，写错一套参数会被当成提示词静默忽略。
    配置项 `param_style` 可以强制覆盖（例如换成自定义接入点 ep-xxx 时）。
    """
    explicit = options.get("param_style")
    if isinstance(explicit, str):
        lowered = explicit.strip().lower()
        if lowered in {"text", "body"}:
            return lowered
    return "text" if model.lower().startswith("doubao-seedance-1") else "body"


class ArkMediaAdapter:
    """火山方舟媒体适配器。"""

    name = NAME
    supports_poll = True

    def build_generate_request(self, request: MediaRequest) -> AdapterCall:
        """生图 → images/generations；生视频 → contents/generations/tasks。"""
        if request.kind == "image":
            payload: dict[str, object] = {
                "model": request.model,
                "prompt": request.prompt[:MAX_IMAGE_PROMPT],
                "response_format": "url",
                "size": request.size or "2K",
                "watermark": False,
            }
            # 有参考图时以图生图，官方要求 data URL 数组
            if request.references:
                payload["image"] = [
                    _image_data_url(path) for path in request.references
                ]
            return AdapterCall(method="POST", path="images/generations", json=payload)

        style = _param_style(request.options, request.model)
        if style == "text":
            flags = _video_flags(request.duration, request.options)
            # 开关本身不能被截断（截掉 --duration 会退回默认时长），先算预算再截提示词
            suffix = " ".join(flags)
            budget = max(0, MAX_VIDEO_PROMPT - len(suffix) - 1)
            text = f"{request.prompt[:budget]} {suffix}".strip()
        else:
            text = request.prompt[:MAX_VIDEO_PROMPT]
        content: list[dict[str, object]] = [{"type": "text", "text": text}]
        # 首帧优先给 first_frame，其余按参考图传（两者语义不同，别混）
        if request.first_frame is not None:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": _image_data_url(request.first_frame)},
                    "role": "first_frame",
                }
            )
        content.extend(
            {
                "type": "image_url",
                "image_url": {"url": _image_data_url(path)},
                "role": "reference_image",
            }
            for path in request.references
        )
        video_payload: dict[str, object] = {
            "model": request.model,
            "content": content,
        }
        if style == "text":
            # 1.x：参数已写进 text 开关，body 只留 model 与 content，
            # 再塞一份顶层字段会让两种来源互相矛盾
            return AdapterCall(
                method="POST", path="contents/generations/tasks", json=video_payload
            )

        video_payload.update(_video_body(request.duration, request.options))
        if request.first_frame is not None:
            # 文档硬约束：首帧任务 ratio 必须 adaptive，否则报 TaskTypeConstraint
            video_payload["ratio"] = "adaptive"
        return AdapterCall(
            method="POST", path="contents/generations/tasks", json=video_payload
        )

    def parse_generate_response(
        self, request: MediaRequest, data: dict[str, object]
    ) -> SubmitResult:
        """生图取 data[0].url；生视频取 id。"""
        if request.kind == "image":
            url = self.extract_url(data, request)
            if url is None:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商未返回图片地址")
            return SubmitResult(url=url)
        remote_id = data.get("id")
        if not isinstance(remote_id, str) or not remote_id:
            raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商未返回视频任务编号")
        return SubmitResult(remote_id=remote_id)

    def build_poll_request(
        self, request: MediaRequest, remote_id: str
    ) -> AdapterCall | None:
        """只有视频需要轮询；图片提交即出结果。"""
        if request.kind != "video":
            return None
        return AdapterCall(method="GET", path=f"contents/generations/tasks/{remote_id}")

    def parse_poll_response(self, data: dict[str, object]) -> PollResult:
        """状态映射：queued/running/pending → pending；succeeded → succeeded。"""
        status = data.get("status")
        if status == "succeeded":
            content = data.get("content")
            url = content.get("video_url") if isinstance(content, dict) else None
            if not isinstance(url, str) or not url:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商未返回视频地址")
            return PollResult(status="succeeded", url=url)
        if status in {"queued", "running", "pending"}:
            return PollResult(status="pending")
        if status in {"failed", "cancelled", "canceled", "expired"}:
            # 额度类错误单独识别，否则用户只会看到「任务失败」无从下手
            error = data.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            if code == "SetLimitExceeded":
                raise ProviderError(
                    "QUOTA_EXCEEDED", "火山方舟额度已用尽，请在控制台核对后重试"
                )
            return PollResult(
                status="failed", error=f"供应商视频任务失败（{status}）"
            )
        raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商返回了未知的任务状态")

    def extract_url(self, data: dict[str, object], request: MediaRequest) -> str | None:
        """图片地址在 data[0].url；视频地址在 content.video_url。"""
        if request.kind == "image":
            images = data.get("data")
            if isinstance(images, list) and images and isinstance(images[0], dict):
                url = images[0].get("url")
                return url if isinstance(url, str) and url else None
            return None
        content = data.get("content")
        if isinstance(content, dict):
            url = content.get("video_url")
            return url if isinstance(url, str) and url else None
        return None


def map_http_error(status_code: int, body: object) -> ProviderError:
    """把方舟 HTTP 错误映射为安全中文提示（绝不回显 Key）。"""
    code = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            raw = error.get("code")
            code = raw if isinstance(raw, str) else None
    if status_code == 429 and code == "SetLimitExceeded":
        return ProviderError("QUOTA_EXCEEDED", "火山方舟额度已用尽，请在控制台核对后重试")
    if status_code == 429:
        return ProviderError("PROVIDER_RATE_LIMIT", "请求过于频繁，请稍后重试")
    if status_code in (401, 403):
        return ProviderError("PROVIDER_AUTH", "API Key 无效或无模型权限，请检查设置页配置")
    if status_code == 404:
        # 404 有两种截然不同的原因，提示必须分开，否则用户不知道是"没开通"还是"写错了"
        if code == "ModelNotOpen":
            return ProviderError(
                "PROVIDER_MODEL_NOT_OPEN",
                "账号尚未开通该模型：请到方舟控制台「模型开通」里开通后再重试",
            )
        return ProviderError(
            "PROVIDER_MODEL_NOT_FOUND",
            "模型 ID 无效或该型号已下线：请在方舟控制台的模型列表中核对可用的模型 ID",
        )
    if status_code >= 500:
        return ProviderError("PROVIDER_UNAVAILABLE", "供应商服务暂时不可用，请稍后重试")
    return ProviderError("PROVIDER_REJECTED", f"供应商拒绝了请求（HTTP {status_code}）")
