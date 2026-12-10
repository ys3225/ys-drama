"""ffmpeg 定位与调用：素材探测、mock 素材、阶段 5 合成三处共用。

为什么需要这层：
    部署环境不保证系统 PATH 里有 ffmpeg。imageio-ffmpeg 会随包附带一份
    静态 ffmpeg 二进制，装上即可用，所以查找顺序是「系统优先、内置兜底」。
    把查找逻辑收在一处，避免每个调用点各写一遍、各自踩不同的坑。

关于 Windows 上的 fontsdir：
    不需要显式指定。此二进制启用了 fontconfig，会自动扫描系统字体目录，
    中文字幕（如 Microsoft YaHei）可直接渲染，实测通过。
    反过来说：手动写 `fontsdir=C\\:/Windows/Fonts` 反而容易因路径转义失败。
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess  # noqa: S404 - 只调用本地 ffmpeg，参数由服务端生成
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class FfmpegMissingError(RuntimeError):
    """环境里找不到 ffmpeg。"""


@lru_cache(maxsize=1)
def ffmpeg_path() -> str | None:
    """返回可用的 ffmpeg 可执行文件路径；都没有则 None。

    结果缓存：每次探测都去 stat 一堆路径没必要。测试里如需改行为，
    用 `ffmpeg_path.cache_clear()` 或 monkeypatch 调用点。
    """
    system = shutil.which("ffmpeg")
    if system:
        return system
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError, OSError):
        # ImportError: 没装；RuntimeError: 平台无内置二进制；OSError: 二进制损坏
        return None


def ffmpeg_available() -> bool:
    """环境是否具备 ffmpeg 能力。"""
    return ffmpeg_path() is not None


def require_ffmpeg() -> str:
    """取 ffmpeg 路径；缺失时抛出带修复指引的异常。"""
    binary = ffmpeg_path()
    if binary is None:
        msg = (
            "未找到 ffmpeg：请安装系统 ffmpeg，或在后端执行 "
            "`uv pip install imageio-ffmpeg`（自带静态二进制）"
        )
        raise FfmpegMissingError(msg)
    return binary


@dataclass(frozen=True)
class FfmpegResult:
    """一次 ffmpeg 调用的结果。"""

    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def tail(self, lines: int = 6) -> str:
        """取 stderr 末尾若干行，用于错误提示（ffmpeg 的诊断信息都在 stderr）。"""
        parts = [line for line in self.stderr.strip().splitlines() if line.strip()]
        return "\n".join(parts[-lines:])


def run_ffmpeg(
    args: list[str], timeout: float = 300.0, cwd: Path | None = None
) -> FfmpegResult:
    """同步执行 ffmpeg（不含二进制名，自动加 -hide_banner -y）。

    Args:
        args: ffmpeg 参数，例如 ["-i", "a.mp4", "out.mp4"]
        timeout: 超时秒数；转码长视频需要放宽
        cwd: 工作目录。滤镜图里的相对路径（如 subtitles=sub.ass）按它解析；
            Windows 下用相对文件名可彻底绕开盘符冒号的转义问题

    Raises:
        FfmpegMissingError: 环境无 ffmpeg
    """
    binary = require_ffmpeg()
    command = [binary, "-hide_banner", "-y", *args]
    try:
        completed = subprocess.run(  # noqa: S603 - 参数由服务端构造
            command,
            capture_output=True,
            text=True,
            errors="ignore",
            timeout=timeout,
            check=False,
            cwd=str(cwd) if cwd is not None else None,
        )
    except subprocess.TimeoutExpired:
        # 超时也返回结果对象而非抛异常：让调用方用同一套 ok/tail 处理失败
        return FfmpegResult(
            returncode=-1, stdout="", stderr=f"ffmpeg 执行超时（{timeout:.0f}s）"
        )
    except OSError as exc:
        return FfmpegResult(returncode=-1, stdout="", stderr=f"ffmpeg 无法执行：{exc}")
    return FfmpegResult(
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
    )


async def run_ffmpeg_async(
    args: list[str], timeout: float = 300.0, cwd: Path | None = None
) -> FfmpegResult:
    """异步执行 ffmpeg，避免阻塞事件循环（转码可能几十秒）。"""
    return await asyncio.to_thread(run_ffmpeg, args, timeout, cwd)
