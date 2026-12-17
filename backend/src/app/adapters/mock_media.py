"""本地 Mock 媒体适配器：不依赖任何外部服务，产出可直接预览的占位素材。

存在意义：
    - 额度耗尽或没有 Key 时，仍能验证「创建 → 队列 → 提交 → 轮询 → 下载 → 落盘」全链路
    - 单元测试不必联网、不必装 ffmpeg
    - 前端在没有真实素材时也有可看的预览图

实现取舍：
    - 图片用纯 Python 直接编码 PNG（zlib + struct），任何环境都能跑，浏览器可直接打开
    - 视频优先用 ffmpeg 生成 2 秒真视频（装了 imageio-ffmpeg 即可）；
      没有 ffmpeg 时退回最小可用 MP4 容器 + 文本标记，并在 Asset.details 里标注占位
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from app.adapters.base import (
    AdapterCall,
    MediaRequest,
    PollResult,
    ProviderError,
    SubmitResult,
)
from app.core.ffmpeg import FfmpegMissingError, run_ffmpeg

NAME = "mock"
SEED_SCHEME = "mock://media"
_WIDTH = 640
_HEIGHT = 360
_PALETTE = (
    (54, 90, 115),
    (112, 73, 87),
    (66, 92, 65),
    (148, 101, 55),
    (92, 78, 132),
    (58, 96, 96),
)


def write_png(path: Path, seed: int) -> None:
    """编码一张纯 Python 生成的 PNG：色块 + 斜向色带，便于肉眼区分不同任务。"""
    r0, g0, b0 = _PALETTE[seed % len(_PALETTE)]
    raw = bytearray()
    for y in range(_HEIGHT):
        raw.append(0)  # PNG 扫描行过滤器：0 = None
        band = (y * 12 // _HEIGHT) % 3
        for x in range(_WIDTH):
            shift = 18 if ((x // 80) + band) % 2 else 0
            raw.extend(
                (
                    min(255, r0 + shift),
                    min(255, g0 + shift),
                    min(255, b0 + shift),
                )
            )
    chunks = [
        (b"IHDR", struct.pack(">IIBBBBB", _WIDTH, _HEIGHT, 8, 2, 0, 0, 0)),
        (b"IDAT", zlib.compress(bytes(raw), 6)),
        (b"IEND", b""),
    ]
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + b"".join(
            struct.pack(">I", len(body))
            + name
            + body
            + struct.pack(">I", zlib.crc32(name + body) & 0xFFFFFFFF)
            for name, body in chunks
        )
    )


def write_placeholder_mp4(path: Path, seed: int) -> None:
    """没有 ffmpeg 时的兜底：写一个带说明文本的最小 MP4 容器。

    这不是可播放视频，只是为了「下载落盘」这一步有真实文件；
    Asset.details 里会标注 placeholder=True，前端据此提示。
    """
    note = (
        f"mock placeholder video #{seed}: ffmpeg 不可用，无法生成可播放视频。"
        " 安装 ffmpeg 或 imageio-ffmpeg 后重新生成。"
    ).encode()
    ftyp = struct.pack(">4sI4sII", b"ftyp", 20, b"isom", 512, 0)
    free = struct.pack(">I", 8 + len(note)) + b"free" + note
    mdat = struct.pack(">I", 8) + b"mdat"
    path.write_bytes(ftyp + free + mdat)


def _write_with_ffmpeg(path: Path, seed: int, duration: int, portrait: bool = False) -> bool:
    """用 ffmpeg 生成 2~5 秒纯色视频；成功返回 True。"""
    r, g, b = _PALETTE[seed % len(_PALETTE)]
    color = f"0x{r:02X}{g:02X}{b:02X}"
    width, height = (_HEIGHT, _WIDTH) if portrait else (_WIDTH, _HEIGHT)
    try:
        result = run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s={width}x{height}:d={duration}:r=24",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            timeout=60,
        )
    except FfmpegMissingError:
        return False
    return result.ok and path.is_file() and path.stat().st_size > 0


def materialize(request: MediaRequest, destination: Path, seed: int) -> bool:
    """把 mock 素材写到 destination。返回是否为占位（非真实可播放视频）。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if request.kind == "image":
        write_png(destination, seed)
        return False
    duration = max(2, min(5, request.duration or 2))
    if _write_with_ffmpeg(destination, seed, duration, request.options.get("ratio") == "9:16"):
        return False
    write_placeholder_mp4(destination, seed)
    return True


class MockMediaAdapter:
    """Mock 适配器：请求不发出网络，runner 识别 mock:// 协议后本地造素材。"""

    name = NAME
    supports_poll = False
    """mock 没有真实远端任务：图片与视频都直出地址，调用方无需轮询。"""

    def build_generate_request(self, request: MediaRequest) -> AdapterCall:
        """只用随机种子表达"这次任务"，方便 runner 造出可区分的素材。"""
        return AdapterCall(
            method="POST",
            path=f"{SEED_SCHEME}/{_seed(request)}",
            json={"prompt": request.prompt, "kind": request.kind},
        )

    def parse_generate_response(
        self, request: MediaRequest, data: dict[str, object]
    ) -> SubmitResult:
        """图片与视频都直接返回 mock 地址（无远端任务、无轮询）。"""
        del data
        return SubmitResult(url=f"{SEED_SCHEME}/{_seed(request)}")

    def build_poll_request(
        self, request: MediaRequest, remote_id: str
    ) -> AdapterCall | None:
        """mock 没有真实远端任务，不给轮询请求。"""
        del request, remote_id
        return None

    def parse_poll_response(self, data: dict[str, object]) -> PollResult:
        """mock 轮询永远直接成功。"""
        del data
        return PollResult(status="succeeded", url=f"{SEED_SCHEME}/0")

    def extract_url(self, data: dict[str, object], request: MediaRequest) -> str | None:
        """mock 的 url 就是种子地址。"""
        del data
        return f"{SEED_SCHEME}/{_seed(request)}"


def _seed(request: MediaRequest) -> int:
    """由提示词派生稳定种子：同一提示词产出同一张图，便于回归对比。"""
    return zlib.crc32(request.prompt.encode("utf-8")) % 997


def seed_from_url(url: str) -> int:
    """从 mock:// 地址还原种子；非 mock 地址抛错，防止误用。"""
    prefix = f"{SEED_SCHEME}/"
    if not url.startswith(prefix):
        raise ProviderError("PROVIDER_MEDIA_URL", "不是 mock 素材地址")
    try:
        return int(url[len(prefix) :])
    except ValueError as exc:
        raise ProviderError("PROVIDER_MEDIA_URL", "mock 素材地址格式错误") from exc
