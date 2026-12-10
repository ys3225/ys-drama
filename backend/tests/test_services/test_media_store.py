"""落盘与探测测试：文件名约定、URL 拼装、图片头解析、校验和。

探测走纯 Python 解析（不依赖 ffmpeg），保证 CI 与本地环境行为一致。
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from app.services.media_probe import probe_media
from app.services.media_store import (
    destination_for,
    public_url,
    relative_media_path,
    sha256_file,
)


def test_relative_path_includes_attempt() -> None:
    """重试必须换文件名，否则会覆盖上一次产物、无法对比。"""

    class _Task:
        id = 7

    assert relative_media_path(_Task(), "image", 0) == "generated/image/7-r0.png"
    assert relative_media_path(_Task(), "video", 2) == "generated/video/7-r2.mp4"


def test_public_url_is_static_prefixed() -> None:
    assert public_url("generated/image/1-r0.png") == "/static/generated/image/1-r0.png"
    assert public_url("/generated/x.png") == "/static/generated/x.png"


async def test_probe_reads_png_dimensions(tmp_path: Path) -> None:
    path = tmp_path / "a.png"
    header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR"
    path.write_bytes(header + struct.pack(">II", 640, 360) + b"\x00" * 8)
    info = await probe_media(path)
    assert (info.width, info.height) == (640, 360)
    assert info.format == "png"


async def test_probe_reads_jpeg_dimensions(tmp_path: Path) -> None:
    """SOF0 段里带宽高；构造一个最小可识别结构。"""
    path = tmp_path / "a.jpg"
    sof = b"\xff\xc0" + struct.pack(">H", 11) + b"\x08" + struct.pack(">HH", 480, 854)
    path.write_bytes(b"\xff\xd8" + sof + b"\x00" * 16)
    info = await probe_media(path)
    assert (info.width, info.height) == (854, 480)
    assert info.format == "jpeg"


async def test_probe_missing_file_returns_unknown(tmp_path: Path) -> None:
    info = await probe_media(tmp_path / "nope.png")
    assert info.width is None and info.duration is None


def test_destination_creates_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "STORAGE_PATH", str(tmp_path / "static"))
    path = destination_for("generated/image/1-r0.png")
    assert path.parent.is_dir()


def test_sha256_is_stable(tmp_path: Path) -> None:
    path = tmp_path / "a.bin"
    path.write_bytes(b"hello")
    first = sha256_file(path)
    second = sha256_file(path)
    assert first == second
    assert len(first) == 64
