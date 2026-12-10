"""阶段 1 验收测试：健康检查 + 剧集/分集 CRUD。"""

from __future__ import annotations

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


async def test_create_episode_requires_existing_drama(client: AsyncClient) -> None:
    """分集不能挂到不存在的剧集下。"""
    response = await client.post(
        "/api/v1/episodes",
        json={"drama_id": 9999, "episode_number": 1, "title": "孤儿子集"},
    )
    assert response.status_code == 404
