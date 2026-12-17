"""任务 API 测试：目标校验、防重复提交、重试约束。

队列在测试中被 conftest 关闭，所以任务停留在 processing——这里只验证接口契约，
真正执行由 test_services/test_task_runner.py 覆盖。
"""

from __future__ import annotations

import asyncio

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import encrypt_secret
from app.models.asset import Character, Storyboard
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.models.task import Asset, SysTask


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
        storyboard = Storyboard(episode_id=episode.id, storyboard_number=1, video_prompt="推近")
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


@pytest.mark.parametrize("kind,target", [("video", "storyboard"), ("image", "character")])
async def test_stale_media_selection(
    client: AsyncClient, seeded: dict[str, int], kind: str, target: str
) -> None:
    """另一个页面把免费通道切到方舟后，旧页面不能按原编号直接提交。"""
    configs = "/api/v1/settings/configs"
    old = (await client.get(configs, params={"service_type": kind})).json()["data"][0]
    url = f"{configs}/{old['id']}"
    updated = await client.put(
        url,
        json={
            "provider": "ark",
            "base_url": "https://example.test/v3",
            "model": "offline-test",
            "api_key": "offline-only",
        },
    )
    assert updated.status_code == 200, updated.text
    payload = {
        "prompt": "清晨",
        f"{target}_id": seeded[target],
        "config_id": old["id"],
        "config_updated_at": old["updated_at"],
    }
    endpoint = f"/api/v1/tasks/{kind}s"
    response = await client.post(endpoint, json=payload)
    assert response.status_code == 409 and "未提交" in response.json()["detail"]
    assert (await client.get("/api/v1/tasks")).json()["data"] == []
    restored = await client.put(url, json={"provider": "mock", "model": f"mock-{kind}"})
    payload["config_updated_at"] = restored.json()["data"]["updated_at"]
    created = await client.post(endpoint, json=payload)
    assert created.status_code == 201 and created.json()["data"]["task"]["provider"] == "mock"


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


async def test_duplicate_target_is_conflict(client: AsyncClient, seeded: dict[str, int]) -> None:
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

    info = await client.get(f"/api/v1/tasks/{task_id}")
    assert info.json()["data"]["retry_requires_confirmation"] is True
    blocked = await client.post(f"/api/v1/tasks/{task_id}/retry")
    assert blocked.status_code == 409
    retried = await client.post(f"/api/v1/tasks/{task_id}/retry", json={"confirm_resubmit": True})
    assert retried.status_code == 201, retried.text
    data = retried.json()["data"]
    assert data["task"]["status"] == "processing"
    assert data["task"]["error_code"] is None


async def test_get_and_list_tasks(client: AsyncClient, seeded: dict[str, int]) -> None:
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


async def test_submit_and_retry_reserve_target_atomically(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同一镜头并发新建和重试，只有一个请求可以入队。"""
    payload = {"storyboard_id": seeded["storyboard"], "prompt": "推近"}
    async with session_factory() as session:
        task = SysTask(
            type="video",
            status="failed",
            provider="mock",
            drama_id=seeded["drama"],
            storyboard_id=seeded["storyboard"],
        )
        session.add(task)
        await session.commit()
    responses = await asyncio.gather(
        client.post("/api/v1/tasks/videos", json=payload),
        client.post("/api/v1/tasks/videos", json=payload),
        client.post(f"/api/v1/tasks/{task.id}/retry"),
        client.post(f"/api/v1/tasks/{task.id}/retry"),
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409]
    active = await client.get("/api/v1/tasks", params={"status": "processing"})
    assert len(active.json()["data"]) == 1


async def test_episode_task_filter_preserves_shared_and_older_active(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """按分集过滤不会混入其他分集或剧集，也不漏掉分页外的老任务。"""
    async with session_factory() as session:
        did = seeded["drama"]
        other = Episode(drama_id=did, episode_number=2, title="第二集")
        session.add(other)
        await session.flush()
        board = Storyboard(episode_id=other.id, storyboard_number=1)
        session.add(board)
        await session.flush()
        session.add_all(
            [
                SysTask(type="video", drama_id=did, storyboard_id=seeded["storyboard"]),
                SysTask(type="image", drama_id=did, status="completed"),
                SysTask(type="video", drama_id=did, storyboard_id=board.id),
                SysTask(type="image", drama_id=did + 1),
            ]
        )
        await session.commit()
    params = {"episode_id": seeded["episode"], "limit": 1}
    response = await client.get("/api/v1/tasks", params=params)
    assert [r["type"] for r in response.json()["data"]] == ["image"]
    response = await client.get("/api/v1/tasks", params={**params, "include_active": True})
    assert [r["type"] for r in response.json()["data"]] == ["image", "video"]


async def test_episode_video_config_and_archived_storyboard(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """分镜优先采用分集指定的配置；删除镜头后不能再提交或重试。"""
    async with session_factory() as session:
        cfg = AIServiceConfig(
            service_type="video",
            provider="mock",
            name="备用",
            base_url="https://mock.invalid",
            api_key=encrypt_secret("local"),
            model="alternate",
        )
        session.add(cfg)
        await session.flush()
        ep = await session.get(Episode, seeded["episode"])
        assert ep
        ep.video_config_id = cfg.id
        await session.commit()
    payload = {"storyboard_id": seeded["storyboard"], "prompt": "推近"}
    result = await client.post("/api/v1/tasks/videos", json=payload)
    task = result.json()["data"]["task"]
    assert task["model"] == "alternate"
    async with session_factory() as session:
        row = await session.get(SysTask, task["id"])
        assert row
        row.status = "failed"
        await session.commit()
    response = await client.delete(f"/api/v1/storyboards/{seeded['storyboard']}")
    assert response.status_code == 200
    assert (await client.post("/api/v1/tasks/videos", json=payload)).status_code == 404
    assert (await client.post(f"/api/v1/tasks/{task['id']}/retry")).status_code == 404


async def test_ark_duration_out_of_range_rejected_before_enqueue(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """方舟视频超出本地适配器支持范围时，禁止静默裁剪时长。"""
    async with session_factory() as session:
        cfg = AIServiceConfig(
            service_type="video",
            provider="ark",
            name="方舟",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            api_key=encrypt_secret("fake"),
            model="test-only",
        )
        session.add(cfg)
        await session.commit()
    payload = {
        "storyboard_id": seeded["storyboard"],
        "prompt": "推近",
        "config_id": cfg.id,
    }
    for duration in (3, 15):
        result = await client.post("/api/v1/tasks/videos", json={**payload, "duration": duration})
        assert result.status_code == 422
        assert "4 至 12" in result.json()["detail"]
    result = await client.post("/api/v1/tasks/videos", json={**payload, "duration": 12})
    assert result.status_code == 201


async def test_queue_limit_rejects_new_work_but_allows_remote_resume(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """容量不足不再创建新订单，已有远端凭据的任务仍能继续轮询。"""
    monkeypatch.setattr(settings, "TASK_QUEUE_MAX_ACTIVE", 1)
    first = await client.post(
        "/api/v1/tasks/images", json={"prompt": "半身像", "character_id": seeded["character"]}
    )
    assert first.status_code == 201
    result = await client.post(
        "/api/v1/tasks/videos", json={"storyboard_id": seeded["storyboard"], "prompt": "推近"}
    )
    assert result.status_code == 429
    async with session_factory() as session:
        task = SysTask(
            type="video",
            status="failed",
            provider="ark",
            task_id="remote-1",
            poll_attempts=7,
            error_code="PROVIDER_TIMEOUT",
            drama_id=seeded["drama"],
            storyboard_id=seeded["storyboard"],
        )
        session.add(task)
        await session.commit()
    response = await client.post(f"/api/v1/tasks/{task.id}/retry")
    assert response.status_code == 201
    async with session_factory() as session:
        row = await session.get(SysTask, task.id)
        assert row and row.task_id == "remote-1" and row.poll_attempts == 7


async def test_reference_must_be_an_image_of_same_drama(
    client: AsyncClient,
    seeded: dict[str, int],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """拒绝把别的剧集或非图片资产作为首帧提交给模型。"""
    async with session_factory() as session:
        other = Asset(type="image", drama_id=seeded["drama"] + 1, local_path="other.png")
        clip = Asset(type="video", drama_id=seeded["drama"], local_path="video.mp4")
        session.add_all([other, clip])
        await session.commit()
    for asset in (other, clip):
        response = await client.post(
            "/api/v1/tasks/videos",
            json={
                "storyboard_id": seeded["storyboard"],
                "prompt": "运镜",
                "first_frame_asset_id": asset.id,
            },
        )
        assert response.status_code == 422
    assert (await client.get("/api/v1/tasks")).json()["data"] == []


@pytest.mark.parametrize("manual", [False, True])
async def test_automatic_video_frame_and_override(
    session_factory: async_sessionmaker[AsyncSession], client: AsyncClient,
    seeded: dict[str,int], manual: bool,
) -> None:
    from sqlalchemy import select

    async with session_factory() as session:
        board = await session.get(Storyboard, seeded["storyboard"])
        model = await session.scalar(select(AIServiceConfig).where(
            AIServiceConfig.service_type == "video"
        ))
        assert board and model
        model.provider = "zhipu"
        model.model = "cogvideox-flash"
        board.composed_image = "/static/shot.png"
        session.add_all([
            Asset(id=i, drama_id=seeded["drama"], type="image", name=path,
                  local_path=path, url="/static/"+path)
            for i, path in ((1,"shot.png"), (2,"manual.png"))
        ])
        await session.commit()
    payload = {"prompt":"推近","storyboard_id": seeded["storyboard"]}
    if manual:
        payload["first_frame_asset_id"] = 2
    res = await client.post("/api/v1/tasks/videos", json=payload)
    assert res.status_code == 201, res.text
    async with session_factory() as session:
        task = await session.get(SysTask, res.json()["data"]["task"]["id"])
        assert task and task.params
        assert task.params["first_frame_asset_id"] == (2 if manual else 1)
        assert not task.params["reference_asset_ids"]


async def test_add_prop_bind_and_invalidate_stale_video(
    session_factory: async_sessionmaker[AsyncSession], client: AsyncClient,
    seeded: dict[str,int],
) -> None:
    async with session_factory() as session:
        board = await session.get(Storyboard, seeded["storyboard"])
        assert board
        board.video_url = "/static/old.mp4"
        board.composed_image = "/static/old.png"
        await session.commit()
    item = {"episode_id":seeded["episode"], "name":"牛腩", "description":"白瓷盘，六块肉"}
    assert (await client.post("/api/v1/assets/props",json=item)).status_code == 201
    assert (await client.post("/api/v1/assets/props",json=item)).status_code == 409
    url = "/api/v1/storyboards/" + str(seeded["storyboard"])
    response = await client.put(url,json={"prop_ids":[1], "character_ids":[seeded["character"]]})
    row = response.json()["data"]
    assert row["props"][0]["name"] == "牛腩"
    assert row["video_url"] and row["status"] == "needs_frame"
    review = await client.get("/api/v1/storyboards/review",params={"episode_id": seeded["episode"]})
    assert "旧版" in review.json()["data"]["blockers"][0]
    assert "旧版" in review.json()["data"]["shot_issues"][str(seeded["storyboard"])][0]


@pytest.mark.parametrize("bound", [True, False])
async def test_frame_uses_bound_cast_scene_and_prop(
    bound: bool,
    session_factory: async_sessionmaker[AsyncSession], client: AsyncClient,
    seeded: dict[str,int],
) -> None:
    from sqlalchemy import select

    from app.agents.tools.agent_tools import AgentTools
    from app.models.asset import Prop, Scene

    async with session_factory() as session:
        did = seeded["drama"]
        ep = seeded["episode"]
        scene = Scene(drama_id=did, location="厨房", time="夜", prompt="木板")
        prop = Prop(drama_id=did, name="菜刀")
        session.add_all([scene,prop])
        await session.flush()
        await AgentTools(session, ep, did).save_storyboards({"storyboards":[{
            "shot_number":2, "video_prompt":"@角色A拿起@菜刀", "scene_id":scene.id,
            "image_prompt":"灰色袖口，菜刀在案板上", "duration":5,
        }]})
        for i, target in enumerate([{"character_id":seeded["character"]},
                                    {"scene_id":scene.id},{"prop_id":prop.id}], 1):
            task = SysTask(drama_id=did,type="image",status="completed",**target)
            session.add(task)
            await session.flush()
            session.add(Asset(id=i,drama_id=did, type="image", image_gen_id=task.id,
                              name=str(i), local_path=f"{i}.png",url=f"/static/{i}.png"))
        await session.commit()
        board = await session.scalar(select(Storyboard).where(Storyboard.storyboard_number == 2))
        assert board
        shot = board.id
    res = await client.post("/api/v1/tasks/images", json={
        "storyboard_id":shot,"prompt":"厨房","use_bound_references":bound,
    })
    assert res.status_code == 201, res.text
    async with session_factory() as session:
        task = await session.get(SysTask, res.json()["data"]["task"]["id"])
        assert task and task.params
        assert task.params["reference_asset_ids"] == ([1, 2, 3] if bound else [])
