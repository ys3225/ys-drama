"""Mock 适配器测试：确定性与"无外部依赖"是它能被用来做回归的前提。"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from app.adapters import mock_media
from app.adapters.base import MediaRequest
from app.adapters.mock_media import MockMediaAdapter, seed_from_url, write_png

ADAPTER = MockMediaAdapter()


def test_adapter_declares_no_polling() -> None:
    """mock 没有远端任务，必须声明不支持轮询，否则调用方会空转等待。"""
    assert ADAPTER.supports_poll is False
    assert ADAPTER.parse_poll_response({}).status == "succeeded"


def test_png_is_valid_and_seed_is_stable() -> None:
    request = MediaRequest(kind="image", prompt="稳定的提示词", model="m")
    first = ADAPTER.extract_url({}, request)
    second = ADAPTER.extract_url({}, request)
    assert first == second
    assert first is not None
    assert seed_from_url(first) >= 0


def test_write_png_has_correct_header(tmp_path: Path) -> None:
    target = tmp_path / "a.png"
    write_png(target, 3)
    data = target.read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", data[16:24])
    assert (width, height) == (mock_media._WIDTH, mock_media._HEIGHT)


def test_video_falls_back_to_placeholder_without_ffmpeg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有 ffmpeg 时显式退回占位文件，并如实返回 placeholder=True。"""
    from app.core.ffmpeg import FfmpegMissingError

    def boom(*args: object, **kwargs: object) -> object:
        raise FfmpegMissingError("no ffmpeg in test env")

    monkeypatch.setattr(mock_media, "run_ffmpeg", boom)
    target = tmp_path / "v.mp4"
    request = MediaRequest(kind="video", prompt="p", model="m", duration=5)
    placeholder = mock_media.materialize(request, target, 1)
    assert placeholder is True
    assert target.is_file() and target.stat().st_size > 0
    assert b"ftyp" in target.read_bytes()[:16]


def test_seed_from_url_rejects_foreign_url() -> None:
    from app.adapters.base import ProviderError

    with pytest.raises(ProviderError):
        seed_from_url("https://evil.example.com/a.png")
