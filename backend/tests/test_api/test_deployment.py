"""生产启动、单工作室访问及服务切换回归。所有状态都在临时测试库中。"""

import secrets
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.base import MediaRequest
from app.adapters.mock_media import materialize
from app.config import Settings, settings
from app.core.seed import seed_defaults
from app.models.agent import AgentBinding
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.models.task import SysTask
from app.services.ai_config import ConfigNotFoundError, get_media_config, validate_service_url
from app.services.media_probe import probe_media

CONFIGS = "/api/v1/settings/configs"


def test_production_environment() -> None:
    """示例密钥、空密码不能用于生产。"""
    cfg = Settings(APP_ENV="production", TASK_QUEUE_ENABLED=True, SECRET_KEY="", STUDIO_PASSWORD="")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        cfg.validate_deployment()
    cfg.SECRET_KEY = secrets.token_urlsafe(36)
    with pytest.raises(RuntimeError, match="STUDIO_PASSWORD"):
        cfg.validate_deployment()
    cfg.STUDIO_PASSWORD = secrets.token_urlsafe(24)
    cfg.validate_deployment()


async def test_studio_login_and_logout(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一登录状态适用于工作室 API、SSE 和素材；健康检查独立。"""
    secret = secrets.token_urlsafe(25)
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "STUDIO_PASSWORD", secret)
    client.base_url = "https://test"
    assert (await client.get("/api/v1/health")).status_code == 200
    assert (await client.get(CONFIGS)).status_code == 401
    assert (await client.get("/static/sample.mp4")).status_code == 401
    assert (await client.post("/api/v1/agent/rewrite-script")).status_code == 401
    response = await client.post("/api/v1/access/login", json={"password": secret})
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]
    assert secret not in response.text
    assert (await client.get(CONFIGS)).status_code == 200
    assert (await client.post("/api/v1/access/logout")).status_code == 200
    assert (await client.get(CONFIGS)).status_code == 401


async def test_seed_and_video_switch(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """新库补齐默认值，重新运行保留用户选择及修改。"""
    async with session_factory.begin() as session:
        await seed_defaults(session)
        chosen = await get_media_config(session, "video")
        assert chosen.provider == "mock"
        binding = await session.get(AgentBinding, "script_rewriter")
        assert binding
        binding.prompt_path = "custom.md"
    response = await client.post(
        CONFIGS,
        json={
            "service_type": "video",
            "provider": "mock",
            "name": "新测试配置",
            "is_default": True,
        },
    )
    assert response.status_code == 201, response.text
    new_id = response.json()["data"]["id"]
    async with session_factory.begin() as session:
        await seed_defaults(session)
        assert (await get_media_config(session, "video")).config_id == new_id
        assert len(list(await session.scalars(select(AIServiceConfig)))) == 2
        assert (await session.get(AgentBinding, "script_rewriter")).prompt_path == "custom.md"
    assert len((await client.get("/api/v1/settings/bindings")).json()["data"]) == 4
    assert len((await client.get("/api/v1/settings/styles")).json()["data"]) == 4
    provider_names = {
        row["name"] for row in (await client.get("/api/v1/settings/providers")).json()["data"]
    }
    # 内置预设至少包含方舟三件套与智谱三件套（新增厂商只增不减）
    expected = {"ark", "ark-image", "ark-video", "zhipu-text", "zhipu-image", "zhipu-video"}
    assert expected <= provider_names
    response = await client.put(f"{CONFIGS}/{chosen.config_id}", json={"is_default": True})
    assert response.status_code == 200
    rows = (await client.get(CONFIGS)).json()["data"]
    assert [row["id"] for row in rows if row["is_default"]] == [chosen.config_id]


async def test_binding_and_busy_config(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """分集选择的配置能够读回，使用中不能删除或换服务。"""
    async with session_factory.begin() as session:
        await seed_defaults(session)
        config = await get_media_config(session, "video")
        session.add(Drama(id=1, title="剧集"))
        session.add(
            Episode(
                id=1, episode_number=1, drama_id=1, title="测试", video_config_id=config.config_id
            )
        )
    episode = (await client.get("/api/v1/episodes/1")).json()["data"]
    assert episode["video_config_id"] == config.config_id
    assert episode["image_config_id"] is None
    response = await client.put("/api/v1/episodes/1", json={"image_config_id": config.config_id})
    assert response.status_code == 422
    path = f"{CONFIGS}/{config.config_id}"
    assert (await client.delete(path)).status_code == 409
    assert (await client.put(path, json={"is_active": False})).status_code == 409
    switch = {
        "provider": "ark",
        "base_url": "https://example.test/v3",
        "model": "offline-test",
        "api_key": "offline-only",
    }
    assert (await client.put(path, json=switch)).status_code == 409
    assert (await client.get(CONFIGS)).json()["data"][0]["provider"] == "mock"
    async with session_factory.begin() as session:
        session.add(SysTask(type="video", config_id=config.config_id, status="processing"))
    assert (await client.put(path, json={"model": "another"})).status_code == 409


async def test_new_provider_validation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """配置切换时必须明确绑定凭据，额外设置不得悄悄失效。"""
    data = {
        "service_type": "image",
        "name": "image",
        "provider": "ark",
        "model": "m",
        "api_key": "local-test",
        "base_url": "https://example.test/v3",
    }
    for invalid in ({"settings": "[]"}, {"settings": "{"}, {"provider": "unknown"}, {"model": ""}):
        response = await client.post(CONFIGS, json={**data, **invalid})
        assert response.status_code == 422
    created = (await client.post(CONFIGS, json=data)).json()["data"]
    url = f"{CONFIGS}/{created['id']}"
    assert (await client.put(url, json={"base_url": "https://new.test/v3"})).status_code == 422
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "PROVIDER_HOSTS", "example.test")
    validate_service_url(data["base_url"])
    with pytest.raises(ConfigNotFoundError):
        validate_service_url("https://new.test/v3")


async def test_mock_portrait(tmp_path: Path) -> None:
    """竖屏 mock 不再产生嵌套黑边。"""
    target = tmp_path / "portrait.mp4"
    request = MediaRequest(kind="video", prompt="小雨", model="mock", options={"ratio": "9:16"})
    assert not materialize(request, target, 1)
    info = await probe_media(target)
    assert (info.width, info.height) == (360, 640)


async def test_manual_storyboards(client: AsyncClient) -> None:
    """无文字模型也可以从空项目手动录入分镜并生成本地视频任务。"""
    drama = (await client.post("/api/v1/dramas", json={"title": "短片"})).json()["data"]
    episode = (
        await client.post(
            "/api/v1/episodes",
            json={
                "drama_id": drama["id"],
                "title": "第一集",
                "episode_number": 1,
            },
        )
    ).json()["data"]
    url = "/api/v1/storyboards"
    payload = {"episode_id": episode["id"], "video_prompt": "小雨"}
    for n in (1, 2):
        response = await client.post(url, json=payload)
        assert response.status_code == 201, response.text
        board = response.json()["data"]
        assert board["storyboard_number"] == n
    assert (await client.post(url, json={**payload, "video_prompt": " "})).status_code == 422
    await client.post(
        CONFIGS,
        json={
            "name": "本地测试",
            "service_type": "video",
            "provider": "mock",
        },
    )
    response = await client.post(
        "/api/v1/tasks/videos", json={"storyboard_id": board["id"], "prompt": board["video_prompt"]}
    )
    assert response.json()["data"]["task"]["provider"] == "mock"
