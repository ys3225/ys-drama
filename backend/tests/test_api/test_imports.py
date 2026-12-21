"""阶段 1 导入接口测试：视频/剧本导入、去重复用、挂载覆盖与旧内容保留。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.ffmpeg import ffmpeg_path
from app.models.asset import Storyboard
from app.models.drama import Episode, EpisodeSnapshot
from app.models.import_job import AssetMount
from app.models.task import Asset


def _make_mp4(directory: Path, name: str, color: str = "red", duration: float = 0.6) -> bytes:
    """用 ffmpeg 生成一个极小但可探测的真实 MP4（不同颜色内容哈希不同）。"""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        pytest.skip("测试环境缺少 ffmpeg")
    target = directory / name
    result = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=64x48:d={duration}:r=10",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", str(target),
        ],
        capture_output=True,
    )
    if result.returncode != 0 or not target.exists():
        pytest.skip("当前 ffmpeg 不支持 lavfi/libx264，跳过导入测试")
    return target.read_bytes()


async def _count(session_factory: async_sessionmaker[AsyncSession], model: type) -> int:
    async with session_factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_new_drama_import_film_script_and_dedup(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    video = _make_mp4(tmp_path, "shot1.mp4", "red")
    batch_res = await client.post(
        "/api/v1/imports/batches",
        json={
            "target_mode": "new",
            "drama_title": "导入新剧",
            "aspect_ratio": "9:16",
            "episode_number": 1,
            "episode_title": "第1集",
            "mount_mode": "episode_film",
            "source_platform": "jimeng",
        },
    )
    assert batch_res.status_code == 201
    batch = batch_res.json()["data"]
    assert batch["drama_created"] is True and batch["episode_created"] is True
    assert batch["drama"]["aspect_ratio"] == "9:16"

    batch_id = batch["id"]
    first = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("shot1.mp4", video, "video/mp4")},
    )
    assert first.status_code == 201, first.text
    item = first.json()["data"]
    assert item["action"] == "created"
    assert item["result"]["probe"]["width"] == 64 and item["result"]["probe"]["height"] == 48
    assert item["result"]["video_type"] == "imported"
    url = item["result"]["url"]
    assert url.startswith("/static/generated/video/import/")
    assert await _count(session_factory, Asset) == 1

    # 同一文件重复导入：复用素材、幂等返回 already_mounted，不新增素材。
    second = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("shot1_again.mp4", video, "video/mp4")},
    )
    assert second.json()["data"]["action"] == "already_mounted"
    assert second.json()["data"]["result"]["reused"] is True
    assert second.json()["data"]["result"]["matched_by"] == "sha256"
    assert await _count(session_factory, Asset) == 1

    script = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "script"},
        files={"file": ("剧本.txt", "第一场 大闹天宫\n孙悟空出场。".encode("utf-8"), "text/plain")},
    )
    assert script.status_code == 201, script.text
    assert script.json()["data"]["action"] == "script_saved"

    detail = (await client.get(f"/api/v1/imports/batches/{batch_id}")).json()["data"]
    assert detail["status"] == "completed"
    assert detail["summary"]["ok"] == 3
    assert detail["episode"]["video_url"] == url
    # 只有整集成片、没有分镜时，换剧本不会把成片标成待重合成。
    assert detail["episode"]["video_stale"] is False
    assert detail["episode"]["script_chars"] > 0

    # 同名新剧被拒绝，提示改为追加已有剧。
    duplicate = await client.post(
        "/api/v1/imports/batches",
        json={"target_mode": "new", "drama_title": "导入新剧", "mount_mode": "episode_film"},
    )
    assert duplicate.status_code == 409


async def test_existing_drama_replace_storyboard_keeps_old(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    drama_id = (await client.post("/api/v1/dramas", json={"title": "大闹天宫"})).json()["data"]["id"]
    episode = (
        await client.post(
            "/api/v1/episodes",
            json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"},
        )
    ).json()["data"]
    episode_id = episode["id"]
    old_film = "/static/generated/compose/old-film.mp4"
    async with session_factory() as session:
        session.add_all(
            [
                Storyboard(
                    episode_id=episode_id, storyboard_number=1, title="天兵压境",
                    video_url="/static/generated/video/198-r0.mp4", status="video_ready",
                ),
                Storyboard(
                    episode_id=episode_id, storyboard_number=2, title="一棒横扫",
                    video_url="/static/generated/video/199-r0.mp4", status="video_ready",
                ),
            ]
        )
        row = await session.get(Episode, episode_id)
        row.video_url = old_film
        row.status = "composed"
        row.video_stale = False
        await session.commit()

    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing",
                "drama_id": drama_id,
                "episode_number": 1,
                "episode_mode": "existing",
                "mount_mode": "storyboard_replace",
                "source_platform": "jimeng",
            },
        )
    ).json()["data"]
    assert batch["drama_created"] is False and batch["episode_created"] is False

    video = _make_mp4(tmp_path, "shot2.mp4", "blue")
    res = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "video"},
        files={"file": ("shot2.mp4", video, "video/mp4")},
    )
    assert res.status_code == 201, res.text
    item = res.json()["data"]
    assert item["action"] == "replaced_mount"
    assert item["result"]["storyboard_number"] == 2
    assert item["result"]["previous_video_url"] == "/static/generated/video/199-r0.mp4"

    detail = (await client.get(f"/api/v1/imports/batches/{batch['id']}")).json()["data"]
    # 旧成片原样保留，只标记待重新合成；不自动合成。
    assert detail["episode"]["video_url"] == old_film
    assert detail["episode"]["video_stale"] is True
    async with session_factory() as session:
        boards = list(
            await session.scalars(
                select(Storyboard)
                .where(Storyboard.episode_id == episode_id)
                .order_by(Storyboard.storyboard_number)
            )
        )
        assert boards[0].video_url == "/static/generated/video/198-r0.mp4"
        assert boards[1].video_url == item["result"]["url"]
        mounts = list(await session.scalars(select(AssetMount)))
        assert len(mounts) == 1 and mounts[0].previous_url == "/static/generated/video/199-r0.mp4"

    # 重复上传同一镜：already_mounted，不产生新挂载记录。
    again = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "video"},
        files={"file": ("shot2.mp4", video, "video/mp4")},
    )
    assert again.json()["data"]["action"] == "already_mounted"
    assert await _count(session_factory, AssetMount) == 1
    assert await _count(session_factory, Asset) == 1


async def test_append_storyboard_and_source_ref_version(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    drama_id = (await client.post("/api/v1/dramas", json={"title": "追加剧"})).json()["data"]["id"]
    (await client.post("/api/v1/episodes", json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"}))
    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
                "source_platform": "jimeng",
            },
        )
    ).json()["data"]
    batch_id = batch["id"]

    red = _make_mp4(tmp_path, "shot_a.mp4", "red")
    blue = _make_mp4(tmp_path, "shot_b.mp4", "blue")
    green = _make_mp4(tmp_path, "shot_c.mp4", "green")

    r1 = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video", "source_ref": "jimeng-job-1"},
        files={"file": ("shot_a.mp4", red, "video/mp4")},
    )
    assert r1.json()["data"]["result"]["storyboard_number"] == 1
    r2 = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("shot_b.mp4", blue, "video/mp4")},
    )
    assert r2.json()["data"]["result"]["storyboard_number"] == 2

    # 同内容换文件名：复用已有素材挂到新分镜，不重复存盘。
    r3 = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("renamed.mp4", red, "video/mp4")},
    )
    assert r3.json()["data"]["action"] == "mounted_existing"
    assert r3.json()["data"]["result"]["storyboard_number"] == 3
    assert await _count(session_factory, Asset) == 2

    # 同一来源的新版本（内容不同）：新建素材并递增 version。
    r4 = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video", "source_ref": "jimeng-job-1"},
        files={"file": ("shot_a_v2.mp4", green, "video/mp4")},
    )
    assert r4.json()["data"]["action"] == "created"
    async with session_factory() as session:
        newest = await session.get(Asset, r4.json()["data"]["asset_id"])
        assert newest.version == 2 and newest.video_type == "imported"
        assert newest.source_ref == "jimeng-job-1"
        boards = list(await session.scalars(select(Storyboard).order_by(Storyboard.storyboard_number)))
        assert [b.storyboard_number for b in boards] == [1, 2, 3, 4]


async def test_video_dedupe_is_scoped_to_drama(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """同一视频跨剧导入必须各建素材，不能复用另一部剧的 Asset。"""
    video = _make_mp4(tmp_path, "shared.mp4", "red")
    drama_ids: list[int] = []
    batch_ids: list[int] = []
    for title in ("跨剧去重甲", "跨剧去重乙"):
        drama_id = (await client.post("/api/v1/dramas", json={"title": title})).json()["data"]["id"]
        await client.post(
            "/api/v1/episodes",
            json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"},
        )
        batch = (
            await client.post(
                "/api/v1/imports/batches",
                json={
                    "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                    "episode_mode": "existing", "mount_mode": "storyboard_append",
                    "source_platform": "jimeng",
                },
            )
        ).json()["data"]
        drama_ids.append(drama_id)
        batch_ids.append(batch["id"])

    results: list[dict[str, object]] = []
    for batch_id, filename in zip(batch_ids, ("a.mp4", "b.mp4")):
        res = await client.post(
            f"/api/v1/imports/batches/{batch_id}/items",
            data={"kind": "video", "source_ref": "shared-job"},
            files={"file": (filename, video, "video/mp4")},
        )
        assert res.status_code == 201, res.text
        results.append(res.json()["data"])

    assert results[0]["action"] == "created"
    assert results[1]["action"] == "created"
    assert results[0]["asset_id"] != results[1]["asset_id"]
    assert await _count(session_factory, Asset) == 2
    async with session_factory() as session:
        assets = list(await session.scalars(select(Asset).order_by(Asset.id)))
        assert [a.drama_id for a in assets] == drama_ids
        assert [a.version for a in assets] == [1, 1]  # 版本按剧隔离
        assert [a.source_ref for a in assets] == ["shared-job", "shared-job"]


async def test_video_reuse_skips_missing_local_file(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """素材文件被移走后不能复用，否则会挂上失效 URL。"""
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setattr(settings, "STORAGE_PATH", str(storage))
    video = _make_mp4(tmp_path, "gone.mp4", "red")
    drama_id = (await client.post("/api/v1/dramas", json={"title": "文件丢失剧"})).json()["data"]["id"]
    await client.post(
        "/api/v1/episodes",
        json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"},
    )
    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
            },
        )
    ).json()["data"]
    first = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "video"},
        files={"file": ("gone.mp4", video, "video/mp4")},
    )
    assert first.status_code == 201, first.text
    first_asset_id = first.json()["data"]["asset_id"]
    async with session_factory() as session:
        asset = await session.get(Asset, first_asset_id)
        local_path = asset.local_path
    assert local_path and (storage / local_path).is_file()
    (storage / local_path).unlink()

    second = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "video"},
        files={"file": ("gone_again.mp4", video, "video/mp4")},
    )
    assert second.status_code == 201, second.text
    assert second.json()["data"]["action"] == "created"
    assert second.json()["data"]["asset_id"] != first_asset_id
    assert await _count(session_factory, Asset) == 2


async def test_script_import_keeps_old_snapshot_and_marks_stale(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    drama_id = (await client.post("/api/v1/dramas", json={"title": "剧本剧"})).json()["data"]["id"]
    episode = (
        await client.post(
            "/api/v1/episodes",
            json={"drama_id": drama_id, "episode_number": 1, "title": "第1集", "script_content": "旧剧本正文"},
        )
    ).json()["data"]
    episode_id = episode["id"]
    async with session_factory() as session:
        session.add(
            Storyboard(
                episode_id=episode_id, storyboard_number=1, title="旧镜",
                video_url="/static/old.mp4", status="video_ready",
            )
        )
        row = await session.get(Episode, episode_id)
        row.video_url = "/static/old-film.mp4"
        row.status = "composed"
        await session.commit()

    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
            },
        )
    ).json()["data"]
    res = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "script"},
        files={"file": ("新剧本.md", "新剧本正文\n第二场".encode("utf-8"), "text/markdown")},
    )
    assert res.status_code == 201, res.text
    assert res.json()["data"]["result"]["script_changed"] is True

    detail = (await client.get(f"/api/v1/imports/batches/{batch['id']}")).json()["data"]
    assert detail["episode"]["video_stale"] is True
    async with session_factory() as session:
        snapshots = list(
            await session.scalars(
                select(EpisodeSnapshot).where(
                    EpisodeSnapshot.episode_id == episode_id,
                    EpisodeSnapshot.snapshot_type == "script",
                )
            )
        )
        assert [s.payload for s in snapshots] == ["旧剧本正文"]
        row = await session.get(Episode, episode_id)
        assert row.script_content.startswith("新剧本正文")

    # 原文再传一次：already_saved，不新增快照。
    same = await client.post(
        f"/api/v1/imports/batches/{batch['id']}/items",
        data={"kind": "script"},
        files={"file": ("新剧本.md", "新剧本正文\n第二场".encode("utf-8"), "text/markdown")},
    )
    assert same.json()["data"]["action"] == "already_saved"
    assert await _count(session_factory, EpisodeSnapshot) == 1


async def test_invalid_imports_record_failed_items(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    drama_id = (await client.post("/api/v1/dramas", json={"title": "校验剧"})).json()["data"]["id"]
    episode_id = (
        await client.post(
            "/api/v1/episodes",
            json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"},
        )
    ).json()["data"]["id"]
    async with session_factory() as session:
        session.add(
            Storyboard(
                episode_id=episode_id, storyboard_number=1, title="旧镜",
                video_url="/static/old.mp4", status="video_ready",
            )
        )
        await session.commit()
    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_replace",
            },
        )
    ).json()["data"]
    batch_id = batch["id"]
    good = _make_mp4(tmp_path, "shot1.mp4", "white")

    # 镜像不存在：404，且不留下孤儿素材。
    missing = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("shot9.mp4", good, "video/mp4")},
    )
    assert missing.status_code == 404
    assert await _count(session_factory, Asset) == 0

    # 扩展名非法
    bad_ext = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video"},
        files={"file": ("clip.avi", good, "video/x-msvideo")},
    )
    assert bad_ext.status_code == 415

    # 扩展名对但内容不是视频
    fake = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "video", "storyboard_number": 1},
        files={"file": ("shot1.mp4", b"not a real video file", "video/mp4")},
    )
    assert fake.status_code == 415

    # 剧本格式不支持
    bad_script = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "script"},
        files={"file": ("剧本.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert bad_script.status_code == 422

    detail = (await client.get(f"/api/v1/imports/batches/{batch_id}")).json()["data"]
    assert detail["status"] == "failed"
    assert detail["summary"] == {"ok": 0, "failed": 4, "total": 4}
    assert all(item["status"] == "failed" and item["error_msg"] for item in detail["items"])

    # 目标集不存在
    missing_ep = await client.post(
        "/api/v1/imports/batches",
        json={
            "target_mode": "existing", "drama_id": drama_id, "episode_number": 8,
            "episode_mode": "existing", "mount_mode": "episode_film",
        },
    )
    assert missing_ep.status_code == 404
    # 指定 create 但集号已存在
    dup_ep = await client.post(
        "/api/v1/imports/batches",
        json={
            "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
            "episode_mode": "create", "mount_mode": "episode_film",
        },
    )
    assert dup_ep.status_code == 409
