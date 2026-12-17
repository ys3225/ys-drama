"""智谱 BigModel 适配器契约测试：请求体形状 + 响应解析 + 错误映射。

智谱与方舟的字段名不同（size 枚举、task_status、video_result[].url），
这些测试确保换厂商时字段映射不被写错。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.adapters.base import MediaRequest, ProviderError
from app.adapters.zhipu_media import (
    MAX_VIDEO_PROMPT,
    ZhipuMediaAdapter,
    map_http_error,
)

ADAPTER = ZhipuMediaAdapter()


def _png(tmp_path: Path, size: int = 8) -> Path:
    path = tmp_path / "ref.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * size)
    return path


def test_image_request_shape() -> None:
    """生图：智谱枚举尺寸 + model + prompt，无 response_format。"""
    request = MediaRequest(kind="image", prompt="角色半身像", model="cogview-3-flash", size="2K")
    call = ADAPTER.build_generate_request(request)
    assert call.method == "POST"
    assert call.path == "images/generations"
    assert call.json is not None
    assert call.json["model"] == "cogview-3-flash"
    assert call.json["size"] == "1024x1024"  # 2K 档位退到安全默认
    assert "response_format" not in call.json


def test_image_request_respects_explicit_size() -> None:
    """options 里显式给出智谱枚举尺寸时优先采用。"""
    request = MediaRequest(
        kind="image",
        prompt="wide shot",
        model="cogview-3-flash",
        options={"size": "1440x720", "quality": "standard"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json["size"] == "1440x720"
    assert call.json["quality"] == "standard"


def test_image_parse_and_extract() -> None:
    """生图响应：data[0].url。"""
    request = MediaRequest(kind="image", prompt="x", model="cogview-3-flash")
    data = {"created": 1, "data": [{"url": "https://cdn.example/a.png"}]}
    result = ADAPTER.parse_generate_response(request, data)
    assert result.url == "https://cdn.example/a.png"
    assert ADAPTER.extract_url(data, request) == "https://cdn.example/a.png"


def test_image_parse_missing_url_raises() -> None:
    request = MediaRequest(kind="image", prompt="x", model="cogview-3-flash")
    with pytest.raises(ProviderError):
        ADAPTER.parse_generate_response(request, {"data": []})


def test_video_request_shape() -> None:
    """生视频：videos/generations + 512 字截断 + duration 映射 5/10。"""
    request = MediaRequest(kind="video", prompt=" cats " * 200, model="cogvideox-flash", duration=8)
    call = ADAPTER.build_generate_request(request)
    assert call.method == "POST"
    assert call.path == "videos/generations"
    assert call.json is not None
    assert call.json["model"] == "cogvideox-flash"
    assert len(str(call.json["prompt"])) <= MAX_VIDEO_PROMPT
    assert call.json["duration"] == 10  # 8 秒向上取 10
    assert call.json["size"] == "1280x720"


def test_video_duration_default_and_first_frame(tmp_path: Path) -> None:
    """缺省时长 5 秒；首帧编码成 data URL 作为 image_url。"""
    ref = _png(tmp_path)
    request = MediaRequest(kind="video", prompt="动起来", model="cogvideox-flash", first_frame=ref)
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json["duration"] == 5
    assert str(call.json["image_url"]).startswith("data:image/png;base64,")


def test_video_parse_submit_and_poll_request() -> None:
    """提交取 id；轮询路径 async-result/{id}。"""
    request = MediaRequest(kind="video", prompt="x", model="cogvideox-flash")
    result = ADAPTER.parse_generate_response(
        request, {"id": "task-123", "task_status": "PROCESSING"}
    )
    assert result.remote_id == "task-123"
    poll = ADAPTER.build_poll_request(request, "task-123")
    assert poll is not None
    assert poll.method == "GET"
    assert poll.path == "async-result/task-123"


def test_video_poll_states() -> None:
    """PROCESSING/SUCCESS/FAIL 三态映射。"""
    pending = ADAPTER.parse_poll_response({"task_status": "PROCESSING"})
    assert pending.status == "pending"
    success = ADAPTER.parse_poll_response(
        {"task_status": "SUCCESS", "video_result": [{"url": "https://cdn.example/v.mp4"}]}
    )
    assert success.status == "succeeded"
    assert success.url == "https://cdn.example/v.mp4"
    failed = ADAPTER.parse_poll_response({"task_status": "FAIL"})
    assert failed.status == "failed"


def test_video_extract_url() -> None:
    request = MediaRequest(kind="video", prompt="x", model="cogvideox-flash")
    data = {"video_result": [{"url": "https://cdn.example/v.mp4", "cover_image_url": "x"}]}
    assert ADAPTER.extract_url(data, request) == "https://cdn.example/v.mp4"


def test_unknown_poll_status_raises() -> None:
    with pytest.raises(ProviderError):
        ADAPTER.parse_poll_response({"task_status": "WAT"})


def test_map_http_error() -> None:
    assert map_http_error(401, {"error": {"code": "x"}}).code == "PROVIDER_AUTH"
    assert map_http_error(429, {}).code == "PROVIDER_RATE_LIMIT"
    assert map_http_error(404, {}).code == "PROVIDER_MODEL_NOT_FOUND"
    assert map_http_error(500, {}).code == "PROVIDER_UNAVAILABLE"
    assert map_http_error(400, {}).code == "PROVIDER_REJECTED"


def test_video_size_respects_portrait_resolution() -> None:
    request = MediaRequest(kind="video", prompt="雨", model="cogvideox-flash",
                           options={"ratio": "9:16", "resolution": "1080p"})
    call = ADAPTER.build_generate_request(request)
    assert call.json and call.json["size"] == "1080x1920"


def test_rejection_shows_only_numeric_code_and_parameter_names() -> None:
    from app.adapters.zhipu_media import map_http_error

    error = map_http_error(400, {"error": {"message": "size invalid private-url", "code": 1210}})
    assert "size" in str(error) and "1210" in str(error) and "private-url" not in str(error)
