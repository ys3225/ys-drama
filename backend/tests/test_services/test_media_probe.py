"""媒体探测：格式归一。

真实场景（实测踩到）：ffmpeg 读静态图走的是 image2 demuxer，报出来的容器名
就是 "image2"，甚至把 PNG 当 mjpeg 流。若直接透传，资产表里 format 会写成一堆
无意义的 "image2"，前端按格式判断的逻辑也跟着错。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.ffmpeg import FfmpegResult
from app.services import media_probe


def _fake_probe(
    monkeypatch: pytest.MonkeyPatch,
    path: Path,
    container: str,
    resolution: str | None = None,
) -> media_probe.MediaInfo:
    """用假的 ffmpeg stderr 驱动探测，避免测试依赖真实二进制。"""

    def fake_run(
        args: list[str], timeout: float = 300.0, cwd: Path | None = None
    ) -> FfmpegResult:
        del timeout, cwd
        assert args[:2] == ["-i", str(path)]
        lines = [f"Input #0, {container}, from '{path.name}':", "  Duration: 00:00:00.04,"]
        if resolution:
            lines.append(f"  Stream #0:0: Video: mjpeg, yuvj420p, {resolution}, 25 fps")
        return FfmpegResult(returncode=1, stdout="", stderr="\n".join(lines))

    monkeypatch.setattr(media_probe, "run_ffmpeg", fake_run)
    return media_probe._probe_with_ffmpeg(path)


def test_still_image_format_uses_suffix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """image2 → png：静态图的真实格式只能从后缀判断。"""
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    info = _fake_probe(monkeypatch, image, "image2", "2848x1600")
    assert info.format == "png"
    assert (info.width, info.height) == (2848, 1600)


def test_jpeg_image_format_uses_suffix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    image = tmp_path / "still.jpeg"
    image.write_bytes(b"\xff\xd8" + b"\x00" * 32)
    info = _fake_probe(monkeypatch, image, "image2")
    assert info.format == "jpeg"


def test_unknown_suffix_keeps_demuxer_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """后缀不认识时不要臆造格式，保留 ffmpeg 原话。"""
    blob = tmp_path / "blob.bin"
    blob.write_bytes(b"\x00" * 16)
    info = _fake_probe(monkeypatch, blob, "image2")
    assert info.format == "image2"


def test_mp4_container_normalized(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """mov,mp4,m4a,... 是同一个 demuxer 的多种后缀，统一报 mp4。"""
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00" * 16)
    info = _fake_probe(monkeypatch, video, "mov,mp4,m4a,3gp,3g2,mj2", "1280x720")
    assert info.format == "mp4"
    assert (info.width, info.height) == (1280, 720)
