"""火山方舟适配器契约测试：请求体形状 + 响应解析 + 错误映射。

这些是「换厂商只改一个文件」的安全网：请求体一旦改错，供应商不会报错而是
给出语义不同的结果（例如 duration 超限被拒、参考图 role 传错变成首帧）。
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from app.adapters.ark_media import (
    MAX_IMAGE_PROMPT,
    MAX_VIDEO_PROMPT,
    ArkMediaAdapter,
    map_http_error,
)
from app.adapters.base import MediaRequest, ProviderError

ADAPTER = ArkMediaAdapter()


def _png(tmp_path: Path, size: int = 8) -> Path:
    path = tmp_path / "ref.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * size)
    return path


def test_image_request_shape(tmp_path: Path) -> None:
    """生图：URL 直出格式 + 尺寸档位 + 关水印。"""
    request = MediaRequest(kind="image", prompt="角色半身像", model="img-model", size="2K")
    call = ADAPTER.build_generate_request(request)
    assert call.method == "POST"
    assert call.path == "images/generations"
    assert call.json is not None
    assert call.json["model"] == "img-model"
    assert call.json["response_format"] == "url"
    assert call.json["size"] == "2K"
    assert call.json["watermark"] is False
    assert "image" not in call.json


def test_image_request_truncates_prompt_and_attaches_reference(tmp_path: Path) -> None:
    """超长提示词截断（不报错）；参考图编码成 data URL。"""
    reference = _png(tmp_path)
    request = MediaRequest(
        kind="image",
        prompt="长" * (MAX_IMAGE_PROMPT + 500),
        model="img-model",
        references=(reference,),
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert len(str(call.json["prompt"])) == MAX_IMAGE_PROMPT
    images = call.json["image"]
    assert isinstance(images, list) and len(images) == 1
    assert str(images[0]).startswith("data:image/png;base64,")
    encoded = str(images[0]).split(",", 1)[1]
    assert base64.b64decode(encoded) == reference.read_bytes()


def test_image_request_rejects_bad_reference(tmp_path: Path) -> None:
    """非图片后缀直接报错，不静默丢图。"""
    bad = tmp_path / "ref.txt"
    bad.write_text("not an image", encoding="utf-8")
    request = MediaRequest(
        kind="image", prompt="p", model="m", references=(bad,)
    )
    with pytest.raises(ProviderError) as exc:
        ADAPTER.build_generate_request(request)
    assert exc.value.code == "PROVIDER_IMAGE_SOURCE"


def _video_text(call_json: dict[str, object]) -> str:
    """取视频请求里 content[0].text（1.x 的开关参数拼在这里）。"""
    content = call_json["content"]
    assert isinstance(content, list)
    first = content[0]
    assert isinstance(first, dict)
    text = first["text"]
    assert isinstance(text, str)
    return text


def test_video_request_roles_and_body_params(tmp_path: Path) -> None:
    """2.x：参数走 body 顶层字段，text 里只剩提示词；首帧/参考图的 role 不能混。"""
    first = _png(tmp_path)
    ref = _png(tmp_path)
    request = MediaRequest(
        kind="video",
        prompt="推近",
        model="vid-model",
        duration=30,
        first_frame=first,
        references=(ref,),
        options={"resolution": "720p", "ratio": "16:9"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.path == "contents/generations/tasks"
    assert call.json is not None
    content = call.json["content"]
    assert isinstance(content, list)
    roles = [
        item.get("role")
        for item in content
        if isinstance(item, dict) and "role" in item
    ]
    assert roles == ["first_frame", "reference_image"]

    assert call.json["duration"] == 12
    assert call.json["resolution"] == "720p"
    assert call.json["watermark"] is False
    assert _video_text(call.json) == "推近"
    assert "--" not in _video_text(call.json)


def test_video_first_frame_forces_adaptive_ratio(tmp_path: Path) -> None:
    """文档硬约束：首帧任务的 ratio 必须 adaptive，配了 16:9 也要压成 adaptive。"""
    request = MediaRequest(
        kind="video",
        prompt="推近",
        model="m",
        first_frame=_png(tmp_path),
        options={"ratio": "16:9"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json["ratio"] == "adaptive"


def test_video_body_defaults() -> None:
    """没配分辨率/比例时不臆造厂商档位；时长与水印显式给出，不依赖默认值。"""
    request = MediaRequest(kind="video", prompt="推近", model="m", duration=5)
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json == {
        "model": "m",
        "content": [{"type": "text", "text": "推近"}],
        "duration": 5,
        "watermark": False,
    }


def test_video_text_style_keeps_legacy_flags() -> None:
    """1.x（param_style=text）：开关写进 text，body 只留 model 与 content。"""
    request = MediaRequest(
        kind="video",
        prompt="推近",
        model="m",
        duration=5,
        options={"resolution": "720p", "ratio": "16:9", "param_style": "text"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert set(call.json) == {"model", "content"}
    text = _video_text(call.json)
    assert text == "推近 --resolution 720p --duration 5 --ratio 16:9 --watermark false"


@pytest.mark.parametrize(
    ("model", "expected_body"),
    [
        ("doubao-seedance-1-0-pro-fast-251015", False),
        ("doubao-seedance-2-5-flash-261115", True),
        ("doubao-seedance-2-0-mini-260615", True),
    ],
)
def test_param_style_follows_model_generation(model: str, expected_body: bool) -> None:
    """不配 param_style 时按模型代际选写法：写错会被静默当提示词，必须默认对。"""
    request = MediaRequest(
        kind="video",
        prompt="推近",
        model=model,
        duration=5,
        options={"resolution": "720p"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert ("resolution" in call.json) is expected_body


def test_video_body_bool_options() -> None:
    request = MediaRequest(
        kind="video",
        prompt="空镜",
        model="m",
        options={"camerafixed": True, "watermark": True, "generate_audio": True},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json["camerafixed"] is True
    assert call.json["watermark"] is True
    assert call.json["generate_audio"] is True


@pytest.mark.parametrize(("given", "expected"), [(None, 5), (1, 4), (5, 5), (99, 12)])
def test_video_duration_clamp(given: int | None, expected: int) -> None:
    request = MediaRequest(kind="video", prompt="p", model="m", duration=given)
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert call.json["duration"] == expected


def test_video_prompt_truncated() -> None:
    request = MediaRequest(kind="video", prompt="x" * (MAX_VIDEO_PROMPT + 10), model="m")
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    assert len(_video_text(call.json)) == MAX_VIDEO_PROMPT


def test_video_text_style_truncation_keeps_flags() -> None:
    """1.x 截断只能截提示词：截掉 --duration 会静默退回默认时长。"""
    request = MediaRequest(
        kind="video",
        prompt="x" * (MAX_VIDEO_PROMPT + 10),
        model="m",
        options={"param_style": "text"},
    )
    call = ADAPTER.build_generate_request(request)
    assert call.json is not None
    text = _video_text(call.json)
    assert len(text) <= MAX_VIDEO_PROMPT
    assert text.endswith("--duration 5 --watermark false")


def test_parse_image_response() -> None:
    request = MediaRequest(kind="image", prompt="p", model="m")
    result = ADAPTER.parse_generate_response(
        request, {"data": [{"url": "https://x.volces.com/a.png"}]}
    )
    assert result.url == "https://x.volces.com/a.png"
    assert result.remote_id is None


def test_parse_image_response_without_url() -> None:
    request = MediaRequest(kind="image", prompt="p", model="m")
    with pytest.raises(ProviderError) as exc:
        ADAPTER.parse_generate_response(request, {"data": []})
    assert exc.value.code == "PROVIDER_BAD_RESPONSE"


def test_parse_video_submit() -> None:
    request = MediaRequest(kind="video", prompt="p", model="m")
    result = ADAPTER.parse_generate_response(request, {"id": "cgt-123"})
    assert result.remote_id == "cgt-123"
    assert result.url is None


def test_poll_request_only_for_video() -> None:
    video = MediaRequest(kind="video", prompt="p", model="m")
    image = MediaRequest(kind="image", prompt="p", model="m")
    call = ADAPTER.build_poll_request(video, "cgt-123")
    assert call is not None and call.path.endswith("cgt-123")
    assert ADAPTER.build_poll_request(image, "x") is None


def test_poll_states() -> None:
    """queued/running → pending；succeeded 带地址；failed 带原因。"""
    assert ADAPTER.parse_poll_response({"status": "queued"}).status == "pending"
    assert ADAPTER.parse_poll_response({"status": "running"}).status == "pending"
    done = ADAPTER.parse_poll_response(
        {"status": "succeeded", "content": {"video_url": "https://x.volces.com/v.mp4"}}
    )
    assert done.status == "succeeded"
    assert done.url == "https://x.volces.com/v.mp4"
    failed = ADAPTER.parse_poll_response({"status": "failed"})
    assert failed.status == "failed"
    assert failed.error


def test_poll_quota_exceeded() -> None:
    """额度耗尽要单独识别，否则用户只看到「任务失败」无从下手。"""
    with pytest.raises(ProviderError) as exc:
        ADAPTER.parse_poll_response(
            {"status": "failed", "error": {"code": "SetLimitExceeded"}}
        )
    assert exc.value.code == "QUOTA_EXCEEDED"


def test_poll_unknown_status_rejected() -> None:
    with pytest.raises(ProviderError) as exc:
        ADAPTER.parse_poll_response({"status": "???"})
    assert exc.value.code == "PROVIDER_BAD_RESPONSE"


@pytest.mark.parametrize(
    ("status_code", "body", "expected"),
    [
        (429, {"error": {"code": "SetLimitExceeded"}}, "QUOTA_EXCEEDED"),
        (429, {}, "PROVIDER_RATE_LIMIT"),
        (401, {}, "PROVIDER_AUTH"),
        (403, {}, "PROVIDER_AUTH"),
        (404, {}, "PROVIDER_MODEL_NOT_FOUND"),
        (404, {"error": {"code": "ModelNotOpen"}}, "PROVIDER_MODEL_NOT_OPEN"),
        (500, {}, "PROVIDER_UNAVAILABLE"),
        (400, {}, "PROVIDER_REJECTED"),
    ],
)
def test_map_http_error(status_code: int, body: object, expected: str) -> None:
    assert map_http_error(status_code, body).code == expected
