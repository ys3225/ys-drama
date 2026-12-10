"""任务 API 测试：目标校验、防重复提交、重试约束。

队列在测试中被 conftest 关闭，所以任务停留在 processing——这里只验证接口契约，
真正执行由 test_services/test_task_runner.py 覆盖。
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import encrypt_secret
from app.models.asset import Character, Storyboard
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.models.task import SysTask


@pytest.fixture
async def seeded(
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, int]:
    """准备一套最小数据：剧集/分集/角色/分镜/图像与视频配置。"""
    async with session_factory() as session:
        drama = Drama(title="接口测试剧")
        session.add(drama)
        await session.flush()
        episode = Episode(drama_id=drama.id, episode_number=1, title="第一集")
        session.add(episode)
        await session.flush()
        character = Character(drama_id=drama.id, name="角色A")
        session.add(character)
        await session.flush()
        storyboard = Storyboard(
            episode_id=episode.id, storyboard_number=1, video_prompt="推近"
        )
        session.add(storyboard)
        for kind in ("image", "video"):
            session.add(
                AIServiceConfig(
                    service_type=kind,
                    provider="mock",
                    name=f"mock-{kind}",
                    base_url="http://127.0.0.1:9/v3",
                    api_key=encrypt_secret("mock-key"),
                    model="mock-model",
                    is_active=True,
                    is_default=True,
                )
            )
        await session.commit()
        return {
            "drama": drama.id,
            "episode": episode.id,
            "character": character.id,
            "storyboard": storyboard.id,
        }


async def test_create_image_task(client: AsyncClient, seeded: dict[str, int]) -> None:
    response = await client.post(
        "/api/v1/tasks/images",
        json={"prompt": "半身像", "character_id": seeded["character"]},
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["task"]["status"] == "processing"
    assert data["task"]["provider"] == "mock"
    assert data["queued_channel"].startswith("image:mock:")
    assert data["task"]["drama_id"] == seeded["drama"]


async def test_image_size_defaults_to_portrait_for_character(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """人像默认竖版：参考模型的 2K 会出 16:9 横图，裁进竖屏成片构图就废了。"""
    response = await client.post(
        "/api/v1/tasks/images",
        json={"prompt": "半身像", "character_id": seeded["character"]},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task"]["id"]

    async with session_factory() as session:
        task = await session.get(SysTask, task_id)
        assert task is not None
        assert task.params["size"] == "1728x2304"


async def test_explicit_image_size_overrides_default(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    response = await client.post(
        "/api/v1/tasks/images",
        json={"prompt": "半身像", "character_id": seeded["character"], "size": "2048x2048"},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task"]["id"]

    async with session_factory() as session:
        task = await session.get(SysTask, task_id)
        assert task is not None
        assert task.params["size"] == "2048x2048"


async def test_create_image_without_target_is_422(
    client: AsyncClient, seeded: dict[str, int]
) -> None:
    del seeded
    response = await client.post("/api/v1/tasks/images", json={"prompt": "半身像"})
    assert response.status_code == 422
    assert "生成目标" in response.json()["detail"]


async def test_create_image_for_missing_target_is_404(
    client: AsyncClient, seeded: dict[str, int]
) -> None:
    del seeded
    response = await client.post(
        "/api/v1/tasks/images", json={"prompt": "半身像", "character_id": 99999}
    )
    assert response.status_code == 404


async def test_duplicate_target_is_conflict(
    client: AsyncClient, seeded: dict[str, int]
) -> None:
    """同一目标连点两次必须挡住第二次，避免重复计费。"""
    payload = {"prompt": "半身像", "character_id": seeded["character"]}
    first = await client.post("/api/v1/tasks/images", json=payload)
    second = await client.post("/api/v1/tasks/images", json=payload)
    assert first.status_code == 201
    assert second.status_code == 409
    assert "进行中" in second.json()["detail"]


async def test_create_video_task(client: AsyncClient, seeded: dict[str, int]) -> None:
    response = await client.post(
        "/api/v1/tasks/videos",
        json={"storyboard_id": seeded["storyboard"], "prompt": "推近", "duration": 5},
    )
    assert response.status_code == 201, response.text
    task = response.json()["data"]["task"]
    assert task["type"] == "video"
    assert task["storyboard_id"] == seeded["storyboard"]


async def test_create_video_for_missing_storyboard_is_404(
    client: AsyncClient, seeded: dict[str, int]
) -> None:
    del seeded
    response = await client.post(
        "/api/v1/tasks/videos", json={"storyboard_id": 99999, "prompt": "推近"}
    )
    assert response.status_code == 404


async def test_retry_only_failed(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """只有 failed 可重试；processing 状态下重试会重复计费，必须拒。"""
    async with session_factory() as session:
        task = SysTask(type="image", status="processing", prompt="p", params={"attempt": 0})
        session.add(task)
        await session.commit()
        task_id = task.id

    blocked = await client.post(f"/api/v1/tasks/{task_id}/retry")
    assert blocked.status_code == 409

    async with session_factory() as session:
        row = await session.get(SysTask, task_id)
        assert row is not None
        row.status = "failed"
        row.error_code = "PROVIDER_TIMEOUT"
        await session.commit()

    retried = await client.post(f"/api/v1/tasks/{task_id}/retry")
    assert retried.status_code == 201, retried.text
    data = retried.json()["data"]
    assert data["task"]["status"] == "processing"
    assert data["task"]["error_code"] is None


async def test_get_and_list_tasks(
    client: AsyncClient, seeded: dict[str, int]
) -> None:
    created = await client.post(
        "/api/v1/tasks/images",
        json={"prompt": "半身像", "character_id": seeded["character"]},
    )
    task_id = created.json()["data"]["task"]["id"]

    detail = await client.get(f"/api/v1/tasks/{task_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["id"] == task_id

    listed = await client.get("/api/v1/tasks", params={"drama_id": seeded["drama"]})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["data"]] == [task_id]

    missing = await client.get("/api/v1/tasks/99999")
    assert missing.status_code == 404


async def test_meta_endpoint(client: AsyncClient) -> None:
    response = await client.get("/api/v1/tasks/meta")
    assert response.status_code == 200
    data = response.json()["data"]
    assert "mock" in data["providers"] and "ark" in data["providers"]
    assert len(data["video_poll_ladder"]) == 3
