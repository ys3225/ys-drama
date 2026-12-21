"""阶段 2 导入测试：分镜表模板/预览/提交、角色场景道具图片上传与绑定。"""

from __future__ import annotations

import csv
import io
import json
import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ffmpeg import ffmpeg_path
from app.models.asset import (
    Character,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.drama import Episode, EpisodeSnapshot
from app.models.import_job import AssetMount
from app.models.task import Asset

SHEET_HEADERS = [
    "镜号", "标题", "段落", "场景", "时间", "景别", "角度", "运镜",
    "画面描述", "视频提示词", "图片提示词", "氛围", "配乐提示", "音效",
    "时长(秒)", "角色", "道具",
]


def _make_image(directory: Path, name: str, color: str = "red") -> bytes:
    """用 ffmpeg 生成真实 PNG（不同颜色内容哈希不同）。"""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        pytest.skip("测试环境缺少 ffmpeg")
    target = directory / name
    result = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=64x48", "-frames:v", "1", str(target),
        ],
        capture_output=True,
    )
    if result.returncode != 0 or not target.exists():
        pytest.skip("当前 ffmpeg 不支持 lavfi 生成 PNG")
    return target.read_bytes()


async def _count(session_factory: async_sessionmaker[AsyncSession], model: type) -> int:
    async with session_factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


def _sheet_csv(rows: list[list[object]], headers: list[str] | None = None) -> bytes:
    headers = headers or SHEET_HEADERS
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


async def _base_drama(client: AsyncClient, title: str) -> tuple[int, int]:
    drama_id = (await client.post("/api/v1/dramas", json={"title": title})).json()["data"]["id"]
    episode_id = (
        await client.post(
            "/api/v1/episodes",
            json={"drama_id": drama_id, "episode_number": 1, "title": "第1集"},
        )
    ).json()["data"]["id"]
    return drama_id, episode_id


async def test_storyboard_template_download_and_parse(client: AsyncClient) -> None:
    csv_res = await client.get("/api/v1/imports/templates/storyboards", params={"format": "csv"})
    assert csv_res.status_code == 200
    assert csv_res.headers["content-type"].startswith("text/csv")
    assert "attachment" in csv_res.headers["content-disposition"]
    assert csv_res.content.startswith(b"\xef\xbb\xbf")
    csv_text = csv_res.content.decode("utf-8-sig")
    assert "镜号" in csv_text and "视频提示词" in csv_text and "时长(秒)" in csv_text

    preview = await client.post(
        "/api/v1/imports/storyboards/preview",
        files={"file": ("模板.csv", csv_res.content, "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()["data"]
    assert data["format"] == "csv"
    assert data["missing_required"] == []
    assert data["summary"]["total"] == 3 and data["summary"]["invalid"] == 0
    assert data["rows"][0]["storyboard_number"] == 1
    assert data["rows"][0]["character_names"] == ["孙悟空"]
    assert data["rows"][1]["character_names"] == ["哪吒", "孙悟空"]
    assert all(row["action"] == "create" for row in data["rows"])

    xlsx_res = await client.get("/api/v1/imports/templates/storyboards", params={"format": "xlsx"})
    assert xlsx_res.status_code == 200
    assert xlsx_res.content[:2] == b"PK"
    workbook = load_workbook(io.BytesIO(xlsx_res.content))
    assert workbook.active.max_row == 4
    workbook.close()
    xlsx_preview = await client.post(
        "/api/v1/imports/storyboards/preview",
        files={
            "file": (
                "模板.xlsx",
                xlsx_res.content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert xlsx_preview.status_code == 200, xlsx_preview.text
    assert xlsx_preview.json()["data"]["summary"]["valid"] == 3

    json_res = await client.get("/api/v1/imports/templates/storyboards", params={"format": "json"})
    assert json_res.status_code == 200
    payload = json.loads(json_res.content)
    assert len(payload["storyboards"]) == 3
    json_preview = await client.post(
        "/api/v1/imports/storyboards/preview",
        files={"file": ("模板.json", json_res.content, "application/json")},
    )
    assert json_preview.status_code == 200, json_preview.text
    assert json_preview.json()["data"]["summary"]["valid"] == 3
    assert json_preview.json()["data"]["rows"][2]["title"] == "大圣问天"

    bad_fmt = await client.get("/api/v1/imports/templates/storyboards", params={"format": "pdf"})
    assert bad_fmt.status_code == 422


async def test_storyboard_preview_validation_and_annotation(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    drama_id, episode_id = await _base_drama(client, "预览校验剧")
    async with session_factory() as session:
        session.add(
            Storyboard(
                episode_id=episode_id, storyboard_number=1, title="旧镜",
                description="旧描述", video_prompt="旧提示词", duration=5,
                video_url="/static/old.mp4", status="video_ready",
            )
        )
        session.add(Character(drama_id=drama_id, name="哪吒"))
        session.add(Prop(drama_id=drama_id, name="混天绫"))
        session.add(
            Scene(
                drama_id=drama_id, episode_id=episode_id, location="南天门",
                time="白天", prompt="南天门",
            )
        )
        await session.commit()

    # 缺少必填列
    missing = await client.post(
        "/api/v1/imports/storyboards/preview",
        files={"file": ("缺列.csv", "标题,画面描述\n测试,描述\n".encode("utf-8"), "text/csv")},
    )
    assert missing.status_code == 200
    body = missing.json()["data"]
    assert body["rows"] == []
    assert body["missing_required"] and "镜号" in body["missing_required"][0]

    # 各类行级错误与提示、存在性标注
    content = _sheet_csv(
        [
            [1, "新标题", 1, "南天门", "夜晚", "远景", "", "推镜", "新描述", "新视频提示词", "", "", "", "", 6, "哪吒、猪八戒", "混天绫"],
            [1, "重复镜号", 1, "", "", "", "", "", "另一段描述", "", "", "", "", "", "", "", ""],
            [2, "", 1, "花果山", "", "", "", "", "只有描述的镜头", "", "", "", "", "", "", "", ""],
            [0, "坏镜号", 1, "", "", "", "", "", "描述", "提示词", "", "", "", "", "abc", "", ""],
            [3, "坏时长", 1, "", "", "", "", "", "描述", "提示词", "", "", "", "", 99, "", ""],
        ]
    )
    res = await client.post(
        "/api/v1/imports/storyboards/preview",
        data={"episode_id": str(episode_id)},
        files={"file": ("校验.csv", content, "text/csv")},
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    rows = data["rows"]
    assert data["summary"]["total"] == 5
    assert data["summary"]["invalid"] == 3
    first = rows[0]
    assert first["exists"] is True and first["action"] == "replace"
    assert first["unmatched_characters"] == ["猪八戒"]
    assert first["unmatched_props"] == [] and first["unmatched_location"] is None
    assert any("重复" in e for e in rows[1]["errors"])
    assert rows[2]["action"] == "create" and rows[2]["video_prompt"] == "只有描述的镜头"
    assert any("视频提示词为空" in w for w in rows[2]["warnings"])
    assert rows[2]["unmatched_location"] == "花果山"
    assert rows[3]["errors"] and "镜号" in rows[3]["errors"][0]
    assert any("1-60" in e for e in rows[4]["errors"])
    assert data["summary"]["create"] == 1 and data["summary"]["replace"] == 1

    # 不支持的扩展名
    bad = await client.post(
        "/api/v1/imports/storyboards/preview",
        files={"file": ("分镜表.pdf", b"%PDF-1.4", "application/pdf")},
    )
    assert bad.status_code == 415


async def test_storyboard_sheet_commit_updates_existing_and_appends(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    drama_id, episode_id = await _base_drama(client, "分镜表导入剧")
    async with session_factory() as session:
        session.add_all(
            [
                Storyboard(
                    episode_id=episode_id, storyboard_number=1, title="旧标题",
                    description="旧描述", video_prompt="旧提示词", duration=4,
                    video_url="/static/generated/video/old-1.mp4", status="video_ready",
                    composed_image="/static/frame-1.jpg",
                ),
                Character(drama_id=drama_id, name="哪吒"),
                Prop(drama_id=drama_id, name="混天绫"),
                Scene(
                    drama_id=drama_id, episode_id=episode_id, location="南天门",
                    time="白天", prompt="南天门",
                ),
            ]
        )
        episode = await session.get(Episode, episode_id)
        episode.video_url = "/static/generated/compose/old-film.mp4"
        episode.status = "composed"
        episode.video_stale = False
        await session.commit()

    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
                "source_platform": "manual_upload",
            },
        )
    ).json()["data"]
    batch_id = batch["id"]

    sheet = _sheet_csv(
        [
            [1, "哪吒迎战", 1, "南天门", "夜晚", "全景", "平视", "横移",
             "哪吒脚踏风火轮冲出", "哪吒脚踏风火轮从云端冲出，混天绫如火焰盘旋",
             "哪吒御风火轮", "紧张", "急促鼓点", "火焰呼啸", 6, "哪吒", "混天绫"],
            [2, "大圣举棒", 2, "南天门", "", "远景", "", "上摇",
             "孙悟空举棒向天", "孙悟空双手举棒指天，十万天兵列阵",
             "", "", "", "", "", "孙悟空、猪八戒", ""],
        ]
    )
    preview = (
        await client.post(
            "/api/v1/imports/storyboards/preview",
            data={"episode_id": str(episode_id)},
            files={"file": ("分镜表.csv", sheet, "text/csv")},
        )
    ).json()["data"]
    assert [row["action"] for row in preview["rows"]] == ["replace", "create"]
    assert preview["rows"][1]["duration"] is None

    commit = await client.post(
        f"/api/v1/imports/batches/{batch_id}/storyboards",
        json={"filename": "分镜表.csv", "rows": preview["rows"]},
    )
    assert commit.status_code == 201, commit.text
    item = commit.json()["data"]
    assert item["kind"] == "storyboard_sheet"
    assert item["action"] == "storyboard_saved"
    result = item["result"]
    assert result["created"] == 1 and result["updated"] == 1 and result["unchanged"] == 0
    assert result["video_stale"] is True
    assert result["snapshot_id"] is not None
    assert result["unmatched_characters"] == ["孙悟空", "猪八戒"]
    assert result["rows"][0]["video_kept"] is True

    async with session_factory() as session:
        boards = list(
            await session.scalars(
                select(Storyboard)
                .where(Storyboard.episode_id == episode_id, Storyboard.deleted_at.is_(None))
                .order_by(Storyboard.storyboard_number)
            )
        )
        assert len(boards) == 2
        first, second = boards
        assert first.title == "哪吒迎战"
        assert first.video_prompt.startswith("哪吒脚踏风火轮")
        assert first.duration == 6
        assert first.video_url == "/static/generated/video/old-1.mp4"
        assert first.status == "video_ready"
        assert first.composed_image == "/static/frame-1.jpg"
        assert first.scene_id is not None
        char_names = list(
            await session.scalars(
                select(Character.name)
                .join(StoryboardCharacter, StoryboardCharacter.character_id == Character.id)
                .where(StoryboardCharacter.storyboard_id == first.id)
            )
        )
        prop_names = list(
            await session.scalars(
                select(Prop.name)
                .join(StoryboardProp, StoryboardProp.prop_id == Prop.id)
                .where(StoryboardProp.storyboard_id == first.id)
            )
        )
        assert char_names == ["哪吒"] and prop_names == ["混天绫"]
        assert second.title == "大圣举棒" and second.status == "pending"
        assert second.duration == 5 and second.video_url is None
        assert second.scene_id is not None
        second_links = await session.scalar(
            select(func.count()).select_from(StoryboardCharacter).where(
                StoryboardCharacter.storyboard_id == second.id
            )
        )
        assert second_links == 0
        snapshot = await session.get(EpisodeSnapshot, result["snapshot_id"])
        assert snapshot is not None and snapshot.snapshot_type == "storyboard_import"
        old = json.loads(snapshot.payload)["boards"][0]
        assert old["fields"]["title"] == "旧标题" and old["duration"] == 4
        assert old["character_names"] == []
        assert old["fields"]["video_prompt"] == "旧提示词"
        episode = await session.get(Episode, episode_id)
        assert episode.video_url == "/static/generated/compose/old-film.mp4"
        assert episode.video_stale is True and episode.status == "composed"

    # 重复提交同一份内容：幂等，不新增快照
    again = await client.post(
        f"/api/v1/imports/batches/{batch_id}/storyboards",
        json={"filename": "分镜表.csv", "rows": preview["rows"]},
    )
    assert again.status_code == 201, again.text
    again_result = again.json()["data"]
    assert again_result["action"] == "storyboard_unchanged"
    assert again_result["result"]["created"] == 0
    assert again_result["result"]["updated"] == 0
    assert again_result["result"]["unchanged"] == 2
    assert again_result["result"]["snapshot_id"] is None
    assert await _count(session_factory, EpisodeSnapshot) == 1

    # 空白单元格保留旧值：只更新视频提示词，标题等仍沿用原值
    partial_csv = _sheet_csv(
        [[1, "", "", "", "", "", "", "", "", "新的视频提示词", "", "", "", "", "", "", ""]]
    )
    partial_preview = (
        await client.post(
            "/api/v1/imports/storyboards/preview",
            data={"episode_id": str(episode_id)},
            files={"file": ("局部.csv", partial_csv, "text/csv")},
        )
    ).json()["data"]
    partial = await client.post(
        f"/api/v1/imports/batches/{batch_id}/storyboards",
        json={"filename": "局部.csv", "rows": partial_preview["rows"]},
    )
    assert partial.status_code == 201, partial.text
    assert partial.json()["data"]["result"]["updated"] == 1
    async with session_factory() as session:
        board = await session.scalar(
            select(Storyboard).where(
                Storyboard.episode_id == episode_id, Storyboard.storyboard_number == 1
            )
        )
        assert board.title == "哪吒迎战" and board.location == "南天门"
        assert board.video_prompt == "新的视频提示词"

    # 只改「段落」列也必须识别为变更并写入 script_scene。
    # 否则合成发布校验会因缺场号只产出 compose_preview。
    scene_only_csv = _sheet_csv(
        [[1, "", 3, "", "", "", "", "", "", "新的视频提示词", "", "", "", "", "", "", ""]]
    )
    scene_only_preview = (
        await client.post(
            "/api/v1/imports/storyboards/preview",
            data={"episode_id": str(episode_id)},
            files={"file": ("只改段落.csv", scene_only_csv, "text/csv")},
        )
    ).json()["data"]
    scene_only = await client.post(
        f"/api/v1/imports/batches/{batch_id}/storyboards",
        json={"filename": "只改段落.csv", "rows": scene_only_preview["rows"]},
    )
    assert scene_only.status_code == 201, scene_only.text
    assert scene_only.json()["data"]["result"]["updated"] == 1
    async with session_factory() as session:
        board = await session.scalar(
            select(Storyboard).where(
                Storyboard.episode_id == episode_id, Storyboard.storyboard_number == 1
            )
        )
        assert board.script_scene == 3
        assert board.video_prompt == "新的视频提示词"  # 其他字段保持原值

    # 校验失败：422 且落失败项
    bad = await client.post(
        f"/api/v1/imports/batches/{batch_id}/storyboards",
        json={
            "filename": "坏表.csv",
            "rows": [
                {"storyboard_number": 2, "description": "重复", "video_prompt": "x"},
                {"storyboard_number": 2, "description": "重复", "video_prompt": "y"},
            ],
        },
    )
    assert bad.status_code == 422
    detail = (await client.get(f"/api/v1/imports/batches/{batch_id}")).json()["data"]
    failed = [item for item in detail["items"] if item["kind"] == "storyboard_sheet" and item["status"] == "failed"]
    assert failed and detail["status"] == "partial"


async def test_asset_image_import_dedupe_update_and_binding(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    drama_id, episode_id = await _base_drama(client, "资产导入剧")
    async with session_factory() as session:
        session.add_all(
            [
                Storyboard(
                    episode_id=episode_id, storyboard_number=1, title="大圣登场",
                    description="孙悟空手持金箍棒站在南天门前",
                    video_prompt="孙悟空举棒", location="南天门", status="pending",
                ),
                Storyboard(
                    episode_id=episode_id, storyboard_number=2, title="哪吒来战",
                    description="哪吒脚踏风火轮迎战",
                    video_prompt="哪吒冲出", location="南天门", status="pending",
                ),
                Storyboard(
                    episode_id=episode_id, storyboard_number=3, title="水帘洞",
                    description="瀑布飞流", video_prompt="水帘洞瀑布",
                    location="水帘洞", status="pending",
                ),
            ]
        )
        await session.commit()

    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
                "source_platform": "manual_upload",
            },
        )
    ).json()["data"]
    batch_id = batch["id"]

    red = _make_image(tmp_path, "red.png", "red")
    blue = _make_image(tmp_path, "blue.png", "blue")
    green = _make_image(tmp_path, "green.png", "green")
    white = _make_image(tmp_path, "white.png", "white")

    # 角色：新建并自动按姓名匹配分镜
    char_res = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "character", "name": "孙悟空", "description": "黄金甲红袍美猴王"},
        files={"file": ("wukong.png", red, "image/png")},
    )
    assert char_res.status_code == 201, char_res.text
    char_item = char_res.json()["data"]
    assert char_item["action"] == "created"
    cr = char_item["result"]
    assert cr["entity_type"] == "character" and cr["entity_id"] > 0
    assert cr["asset_created"] is True and cr["image_changed"] is True
    assert cr["image_url"].startswith("/static/generated/image/import/")
    assert cr["episode_linked"] is True and cr["auto_bind"] is True
    assert cr["bound_storyboards"] == [1]
    assert cr["newly_bound_storyboards"] == [1]
    assert cr["width"] == 64 and cr["height"] == 48

    async with session_factory() as session:
        character = await session.get(Character, cr["entity_id"])
        assert character.name == "孙悟空" and character.image_url == cr["image_url"]
        image_asset = await session.get(Asset, cr["asset_id"])
        assert image_asset.type == "image" and image_asset.category == "imported"
        assert image_asset.checksum_sha256
    assert await _count(session_factory, Asset) == 1
    assert await _count(session_factory, EpisodeCharacter) == 1
    assert await _count(session_factory, StoryboardCharacter) == 1
    assert await _count(session_factory, AssetMount) == 0

    # 同内容重复上传：复用素材与实体，幂等
    repeat = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "character", "name": "孙悟空"},
        files={"file": ("wukong-again.png", red, "image/png")},
    )
    assert repeat.status_code == 201, repeat.text
    rr = repeat.json()["data"]
    assert rr["action"] == "already_mounted"
    assert rr["asset_id"] == cr["asset_id"]
    assert rr["result"]["created"] is False
    assert rr["result"]["image_changed"] is False
    assert rr["result"]["asset_created"] is False
    assert await _count(session_factory, Asset) == 1
    assert await _count(session_factory, Character) == 1
    assert await _count(session_factory, AssetMount) == 0

    # 同名换图：更新实体图片，旧图保留，写挂载历史
    changed = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "character", "name": "孙悟空"},
        files={"file": ("wukong-v2.png", blue, "image/png")},
    )
    assert changed.status_code == 201, changed.text
    ur = changed.json()["data"]
    assert ur["action"] == "updated_existing"
    assert ur["result"]["created"] is False and ur["result"]["image_changed"] is True
    assert ur["result"]["previous_image_url"] == cr["image_url"]
    assert ur["result"]["image_url"] != cr["image_url"]
    assert await _count(session_factory, Asset) == 2
    assert await _count(session_factory, Character) == 1
    assert await _count(session_factory, EpisodeCharacter) == 1
    mounts = []
    async with session_factory() as session:
        mounts = list(await session.scalars(select(AssetMount)))
        old_asset = await session.get(Asset, cr["asset_id"])
        assert old_asset is not None and old_asset.url == cr["image_url"]
    assert len(mounts) == 1
    assert mounts[0].mount_role == "character_image"
    assert mounts[0].previous_url == cr["image_url"]

    # 第二个角色：内容复用已有红色素材，显式镜号只绑第 2 镜
    nezha = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "character", "name": "哪吒", "storyboard_numbers": "2"},
        files={"file": ("nezha.png", red, "image/png")},
    )
    assert nezha.status_code == 201, nezha.text
    nr = nezha.json()["data"]["result"]
    assert nr["created"] is True and nr["asset_created"] is False
    assert nr["bound_storyboards"] == [2] and nr["auto_bind"] is False
    assert await _count(session_factory, Asset) == 2
    assert await _count(session_factory, Character) == 2
    assert await _count(session_factory, StoryboardCharacter) == 2
    assert await _count(session_factory, EpisodeCharacter) == 2

    # 道具：自动匹配第 1 镜描述中的「金箍棒」
    prop_res = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "prop", "name": "金箍棒", "description": "定海神针"},
        files={"file": ("staff.png", green, "image/png")},
    )
    assert prop_res.status_code == 201, prop_res.text
    pr = prop_res.json()["data"]["result"]
    assert pr["entity_type"] == "prop" and pr["created"] is True
    assert pr["bound_storyboards"] == [1]
    assert await _count(session_factory, Prop) == 1
    assert await _count(session_factory, EpisodeProp) == 1
    assert await _count(session_factory, StoryboardProp) == 1
    assert await _count(session_factory, Asset) == 3

    # 场景：按地点匹配第 3 镜，并回写分镜 scene_id
    scene_res = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "scene", "name": "水帘洞", "scene_time": "清晨"},
        files={"file": ("cave.png", white, "image/png")},
    )
    assert scene_res.status_code == 201, scene_res.text
    sr = scene_res.json()["data"]["result"]
    assert sr["entity_type"] == "scene" and sr["created"] is True
    assert sr["bound_storyboards"] == [3]
    assert await _count(session_factory, Scene) == 1
    assert await _count(session_factory, EpisodeScene) == 1
    async with session_factory() as session:
        board3 = await session.scalar(
            select(Storyboard).where(Storyboard.storyboard_number == 3)
        )
        scene_row = await session.get(Scene, sr["entity_id"])
        assert scene_row.location == "水帘洞" and scene_row.time == "清晨"
        assert board3.scene_id == scene_row.id
    assert await _count(session_factory, Asset) == 4

    # 同名场景换图：复用场景记录，保留旧图并记录挂载
    scene2 = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "scene", "name": "水帘洞"},
        files={"file": ("cave2.png", red, "image/png")},
    )
    assert scene2.status_code == 201, scene2.text
    sr2 = scene2.json()["data"]
    assert sr2["action"] == "updated_existing"
    assert sr2["result"]["image_changed"] is True
    assert await _count(session_factory, Scene) == 1
    assert await _count(session_factory, Asset) == 4
    assert await _count(session_factory, AssetMount) == 2

    # auto_bind=false：只入库绑定分集，不自动绑分镜
    no_bind = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "prop", "name": "混天绫", "auto_bind": "false"},
        files={"file": ("ribbon.png", blue, "image/png")},
    )
    assert no_bind.status_code == 201, no_bind.text
    nb = no_bind.json()["data"]["result"]
    assert nb["created"] is True and nb["bound_storyboards"] == []
    assert await _count(session_factory, Prop) == 2
    assert await _count(session_factory, EpisodeProp) == 2
    assert await _count(session_factory, StoryboardProp) == 1


async def test_asset_import_rejects_bad_files(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    drama_id, episode_id = await _base_drama(client, "资产校验剧")
    batch = (
        await client.post(
            "/api/v1/imports/batches",
            json={
                "target_mode": "existing", "drama_id": drama_id, "episode_number": 1,
                "episode_mode": "existing", "mount_mode": "storyboard_append",
            },
        )
    ).json()["data"]
    batch_id = batch["id"]

    bad_ext = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "character", "name": "孙悟空"},
        files={"file": ("wukong.gif", b"GIF89a", "image/gif")},
    )
    assert bad_ext.status_code == 415

    fake_png = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "prop", "name": "假图"},
        files={"file": ("fake.png", b"not a png file", "image/png")},
    )
    assert fake_png.status_code == 415

    bad_kind = await client.post(
        f"/api/v1/imports/batches/{batch_id}/items",
        data={"kind": "unknown"},
        files={"file": ("x.png", b"not a png file", "image/png")},
    )
    assert bad_kind.status_code == 422

    assert await _count(session_factory, Character) == 0
    assert await _count(session_factory, Prop) == 0
    assert await _count(session_factory, Asset) == 0
    assert await _count(session_factory, EpisodeCharacter) == 0
