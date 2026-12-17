"""媒体探测：拿到宽高/时长/容器格式，用于资产卡片展示与合法性校验。

为什么需要纯 Python 回退：
    探测失败不应让任务失败，否则会把"环境缺工具"误报成"供应商返回坏素材"。
    策略是两层：
        1) 有 ffmpeg → 用 ffmpeg -i 读元信息（视频的唯一可靠来源）
        2) ffmpeg 缺尺寸或不可用 → 图片走文件头解析（PNG/JPEG 精确）
    注意 ffmpeg 把静态图当 1 帧视频，会给 Duration 但不给宽高（见 probe_media）。
    探测不到不等于素材无效，调用方据此只记录、不做硬校验。
"""

from __future__ import annotations

import asyncio
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from app.core.ffmpeg import ffmpeg_path, run_ffmpeg

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_SIZE_RE = re.compile(
    r"^\s*Stream #\d+:\d+[^\n]*?\bVideo:[^\n]*?\b(\d{2,5})x(\d{2,5})\b", re.MULTILINE
)
_FORMAT_RE = re.compile(r"Input #0,\s*([^,]+)")
_AUDIO_RE = re.compile(r"^\s*Stream #\d+:\d+[^\n]*?\bAudio:", re.MULTILINE)

_SUFFIX_FORMATS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".gif": "gif",
}
"""图片后缀 → 规范格式名；ffmpeg 对静态图只报 image2，看不出真实类型。"""


@dataclass(frozen=True)
class MediaInfo:
    """素材元信息；unknown 字段为 None，不臆造。"""

    width: int | None = None
    height: int | None = None
    duration: float | None = None
    format: str | None = None
    probe_tool: str | None = None
    has_audio: bool = False


def _normalize_format(raw: str | None) -> str | None:
    """把 ffmpeg 的复合容器名归一成常见写法。

    ffmpeg 对 MP4 报 `mov,mp4,m4a,3gp,3g2,mj2`（同一 demuxer 管多种后缀），
    前端要拿它做展示与格式判断，直接透传会得到 "mov" 这种误导性结果。
    """
    if not raw:
        return None
    lowered = raw.lower()
    first = lowered.split(",")[0].strip()
    if "mp4" in lowered or first in {"mov", "m4a", "3gp", "3g2", "mj2"}:
        return "mp4"
    if "webm" in lowered:
        return "webm"
    # ffmpeg 的单图 demuxer 叫 png_pipe / jpeg_pipe 之类，后缀是内部实现细节
    if first.endswith("_pipe"):
        first = first.removesuffix("_pipe")
    return first or None


def _format_from_suffix(path: Path) -> str | None:
    """按文件后缀推断图片格式。"""
    return _SUFFIX_FORMATS.get(path.suffix.lower())


def _probe_with_ffmpeg(path: Path) -> MediaInfo:
    """用 ffmpeg -i 读元信息（ffmpeg 会把信息打到 stderr）。"""
    text = run_ffmpeg(["-i", str(path)], timeout=30).stderr
    duration: float | None = None
    match = _DURATION_RE.search(text)
    if match:
        hours, minutes, seconds = match.groups()
        duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    width = height = None
    size = _SIZE_RE.search(text)
    if size:
        width, height = int(size.group(1)), int(size.group(2))
    fmt = _FORMAT_RE.search(text)
    raw_format = _normalize_format(fmt.group(1) if fmt else None)
    # ffmpeg 把任何静态图都交给 image2 demuxer（它甚至把 PNG 当 mjpeg 流），
    # 报出来的 "image2" 只是解复用器名，真实格式只能从后缀判断。
    if raw_format is not None and raw_format.startswith("image2"):
        raw_format = _format_from_suffix(path) or raw_format
    return MediaInfo(
        width=width,
        height=height if width is not None else None,
        duration=duration,
        format=raw_format,
        probe_tool="ffmpeg",
        has_audio=bool(_AUDIO_RE.search(text)),
    )


def _probe_png(data: bytes) -> MediaInfo | None:
    """PNG：IHDR 紧跟 8 字节签名 + 4 字节长度 + 4 字节类型。"""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24:
        return None
    width, height = struct.unpack(">II", data[16:24])
    return MediaInfo(width=width, height=height, format="png", probe_tool="header")


def _probe_jpeg(data: bytes) -> MediaInfo | None:
    """JPEG：扫描段找到 SOF0~SOF3 取宽高。"""
    if not data.startswith(b"\xff\xd8"):
        return None
    index = 2
    length = len(data)
    while index + 9 < length:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            return MediaInfo(width=width, height=height, format="jpeg", probe_tool="header")
        segment = struct.unpack(">H", data[index + 2 : index + 4])[0]
        index += 2 + segment
    return None


def _probe_header(path: Path) -> MediaInfo:
    """纯 Python 回退：只认得图片格式，视频返回空信息。"""
    try:
        with path.open("rb") as stream:
            head = stream.read(64 * 1024)
    except OSError:
        return MediaInfo()
    return _probe_png(head) or _probe_jpeg(head) or MediaInfo()


async def probe_media(path: Path) -> MediaInfo:
    """探测素材元信息；任何异常都降级为"未知"，不阻断主流程。

    判定顺序（踩过的坑）：
        ffmpeg 把静态图当作「1 帧视频」处理，会报 Duration≈0.04 却不给宽高。
        所以不能"ffmpeg 有输出就用"——必须确认它真的拿到了宽高，
        否则退回文件头解析（PNG/JPEG 能给出精确尺寸）。
    """
    if not path.is_file():
        return MediaInfo()
    ffmpeg_info: MediaInfo | None = None
    if ffmpeg_path() is not None:
        try:
            ffmpeg_info = await asyncio.to_thread(_probe_with_ffmpeg, path)
        except (OSError, RuntimeError):
            ffmpeg_info = None
        else:
            if ffmpeg_info.width is not None:
                return ffmpeg_info
    header_info = _probe_header(path)
    if header_info.width is not None:
        return header_info
    return ffmpeg_info or header_info
