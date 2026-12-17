"""阶段 1 验收测试：健康检查 + 剧集/分集 CRUD。"""

from __future__ import annotations

import asyncio

from httpx import AsyncClient


async def test_health(client: AsyncClient) -> None:
    """健康检查返回 ok 与版本号。"""
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    assert payload["data"]["status"] == "ok"
    assert "0.1.0" in payload["data"]["version"]


async def test_drama_crud(client: AsyncClient) -> None:
    """剧集增删改查 + 软删除后不可见。"""
    created = await client.post("/api/v1/dramas", json={"title": "测试短剧"})
    assert created.status_code == 201
    drama_id = created.json()["data"]["id"]
    assert created.json()["data"]["title"] == "测试短剧"

    listed = await client.get("/api/v1/dramas")
    assert listed.json()["data"]["total"] == 1

    detail = await client.get(f"/api/v1/dramas/{drama_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["id"] == drama_id

    updated = await client.put(
        f"/api/v1/dramas/{drama_id}",
        json={"title": "改名后的短剧", "status": "active"},
    )
    assert updated.json()["data"]["title"] == "改名后的短剧"
    assert updated.json()["data"]["status"] == "active"

    deleted = await client.delete(f"/api/v1/dramas/{drama_id}")
    assert deleted.status_code == 200
    assert (await client.get(f"/api/v1/dramas/{drama_id}")).status_code == 404
    assert (await client.get("/api/v1/dramas")).json()["data"]["total"] == 0


async def test_episode_crud(client: AsyncClient) -> None:
    """分集 CRUD 与按剧集过滤。"""
    drama_id = (await client.post("/api/v1/dramas", json={"title": "带分集的剧"})).json()["data"][
        "id"
    ]

    created = await client.post(
        "/api/v1/episodes",
        json={"drama_id": drama_id, "episode_number": 1, "title": "第一集"},
    )
    assert created.status_code == 201
    episode_id = created.json()["data"]["id"]

    by_drama = await client.get(f"/api/v1/episodes?drama_id={drama_id}")
    assert by_drama.json()["data"]["total"] == 1
    assert by_drama.json()["data"]["items"][0]["title"] == "第一集"

    updated = await client.put(
        f"/api/v1/episodes/{episode_id}",
        json={"script_content": "## S01 | 内景 · 客厅 | 夜"},
    )
    assert "S01" in updated.json()["data"]["script_content"]

    assert (await client.delete(f"/api/v1/episodes/{episode_id}")).status_code == 200
    assert (await client.get(f"/api/v1/episodes/{episode_id}")).status_code == 404
    assert (await client.get(f"/api/v1/dramas/{drama_id}")).json()["data"]["total_episodes"] == 0


async def test_duplicate_episode_number(client: AsyncClient) -> None:
    """同剧不能创建重复的活动集号，删除后可以重新使用。"""
    drama = (await client.post("/api/v1/dramas", json={"title": "测试剧"})).json()["data"]
    payload = {"drama_id": drama["id"], "title": "开场", "episode_number": 1}
    created = await client.post("/api/v1/episodes", json=payload)
    assert created.status_code == 201
    assert (await client.post("/api/v1/episodes", json=payload)).status_code == 409
    assert (await client.delete(f"/api/v1/episodes/{created.json()['data']['id']}")).is_success
    assert (await client.post("/api/v1/episodes", json=payload)).status_code == 201


async def test_create_episode_requires_existing_drama(client: AsyncClient) -> None:
    """分集不能挂到不存在的剧集下。"""
    response = await client.post(
        "/api/v1/episodes",
        json={"drama_id": 9999, "episode_number": 1, "title": "孤儿子集"},
    )
    assert response.status_code == 404


async def test_concurrent_duplicate_episode(client: AsyncClient) -> None:
    """并发创建同一集号只允许一个请求成功，剧集数量和列表保持一致。"""
    drama = (await client.post("/api/v1/dramas", json={"title": "并发创建"})).json()["data"]
    payload = {"drama_id": drama["id"], "title": "开场", "episode_number": 1}
    responses = await asyncio.gather(
        *(client.post("/api/v1/episodes", json=payload) for _ in range(3))
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409]
    listed = await client.get("/api/v1/episodes", params={"drama_id": drama["id"]})
    assert listed.json()["data"]["total"] == 1
    parent = await client.get(f"/api/v1/dramas/{drama['id']}")
    assert parent.json()["data"]["total_episodes"] == 1


async def test_concurrent_append_and_recreate_shot(client: AsyncClient) -> None:
    """并发新增的镜号唯一，删除末镜重建时可以复用编号，但不能复用原记录。"""
    drama = (await client.post("/api/v1/dramas", json={"title": "并发分镜"})).json()["data"]
    episode = await client.post(
        "/api/v1/episodes", json={"drama_id": drama["id"], "title": "开场", "episode_number": 1}
    )
    episode_id = episode.json()["data"]["id"]
    url = "/api/v1/storyboards"
    responses = await asyncio.gather(
        *(
            client.post(url, json={"episode_id": episode_id, "video_prompt": prompt})
            for prompt in ("日出", "正午", "日落")
        )
    )
    assert all(r.status_code == 201 for r in responses)
    shots = sorted((r.json()["data"] for r in responses), key=lambda s: s["storyboard_number"])
    assert [s["storyboard_number"] for s in shots] == [1, 2, 3]
    previous = f"{url}/{shots[-1]['id']}"
    assert (await client.delete(previous)).is_success
    replacement = await client.post(url, json={"episode_id": episode_id, "video_prompt": "夜景"})
    assert replacement.status_code == 201
    current = replacement.json()["data"]
    assert current["storyboard_number"] == 3 and current["id"] != shots[-1]["id"]
    assert (await client.get(previous)).status_code == 404
    listed = await client.get(url, params={"episode_id": episode_id})
    assert [s["id"] for s in listed.json()["data"]] == [
        shots[0]["id"],
        shots[1]["id"],
        current["id"],
    ]


async def test_library_filters_and_ignores_archived_shots(client: AsyncClient) -> None:
    for title in ("雨天", "雨夜", "100%"):
        response = await client.post("/api/v1/dramas", json={"title": title})
        drama_id = response.json()["data"]["id"]
    page = await client.get("/api/v1/dramas", params={"q": "雨", "page_size": 1, "sort": "title"})
    assert page.json()["data"]["total"] == 2
    assert page.json()["data"]["items"][0]["title"] == "雨夜"
    episode = await client.post("/api/v1/episodes", json={
        "drama_id": drama_id, "title": "开场", "episode_number": 1,
    })
    episode_id = episode.json()["data"]["id"]
    shot = await client.post("/api/v1/storyboards", json={
        "episode_id": episode_id, "duration": 4, "video_prompt": "雨停了",
    })
    result = (await client.get("/api/v1/dramas", params={"q": "%"})).json()["data"]
    assert result["total"] == 1
    card = result["items"][0]
    assert card["shots"] == 1 and card["seconds"] == 4 and card["episode_id"] == episode_id
    assert (await client.delete(f"/api/v1/storyboards/{shot.json()['data']['id']}")).is_success
    assert not (await client.get("/api/v1/dramas")).json()["data"]["items"][0]["shots"]
