"""分镜工具落库测试：绕开 LLM 直接驱动工具，验证数据层正确性。

覆盖三件事：
    1. read_storyboard_context 能读到剧本/角色（含造型卡）/场景/道具
    2. save_storyboards 的 shot_number → storyboard_number 映射、角色道具关联、
       replace_existing 归档旧分镜（整集重拆不留旧镜头）
    3. update_storyboard 只改传入字段，关联可整体替换
"""

from __future__ import annotations

import json

from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.tools.agent_tools import AgentTools
from app.models.asset import (
    Character,
    CharacterStyling,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.drama import Drama, Episode


async def _seed(factory: async_sessionmaker[AsyncSession]) -> tuple[int, int, int, int, int]:
    """建剧集/分集/角色（带造型卡）/场景/道具，返回各 id。"""
    async with factory() as session:
        drama = Drama(title="分镜测试剧")
        session.add(drama)
        await session.flush()
        ep = Episode(
            drama_id=drama.id,
            episode_number=1,
            title="第一集",
            content="小说原文",
            script_content="## S01 | 内景 · 深夜办公室 | 夜\n林小雨：这份方案我改到第五版了。",
        )
        session.add(ep)
        await session.flush()
        char = Character(drama_id=drama.id, name="林小雨", appearance="短发，米色风衣")
        session.add(char)
        await session.flush()
        styling = CharacterStyling(
            drama_id=drama.id, character_id=char.id, name="晚宴礼服", styling="黑色长裙"
        )
        scene = Scene(
            drama_id=drama.id,
            episode_id=ep.id,
            location="深夜办公室",
            time="夜",
            prompt="深夜办公室，只有台灯亮着",
        )
        prop = Prop(drama_id=drama.id, name="方案文件", type="道具", description="客户方案")
        session.add_all([styling, scene, prop])
        await session.flush()
        await session.commit()
        return drama.id, ep.id, char.id, scene.id, prop.id


async def test_read_context_includes_script_and_assets(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """上下文要带剧本、角色（含造型卡）、场景、道具，供提示词按名字引用。"""
    did, eid, char_id, _, _ = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        payload = json.loads(await tools.read_storyboard_context({}))

    assert "第五版" in payload["script"]
    assert payload["characters"][0]["id"] == char_id
    assert payload["characters"][0]["stylings"][0]["name"] == "晚宴礼服"
    assert payload["scenes"][0]["location"] == "深夜办公室"
    assert payload["props"][0]["name"] == "方案文件"


async def test_read_context_rejects_episode_without_script(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """没有剧本时返回可读错误串（模型据此自检），而不是抛异常。"""
    async with session_factory() as session:
        drama = Drama(title="空剧")
        session.add(drama)
        await session.flush()
        ep = Episode(drama_id=drama.id, episode_number=1, title="空集")
        session.add(ep)
        await session.commit()
        did, eid = drama.id, ep.id

    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        msg = await tools.read_storyboard_context({})
        assert msg.startswith("错误")


async def test_save_storyboards_maps_fields_and_links(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """shot_number 落到 storyboard_number，角色/道具关联与造型卡都要写入。"""
    did, eid, char_id, scene_id, prop_id = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        msg = await tools.save_storyboards(
            {
                "replace_existing": True,
                "storyboards": [
                    {
                        "shot_number": 1,
                        "title": "深夜加班",
                        "duration": 12,
                        "scene_id": scene_id,
                        "description": "林小雨说：「第五版了。」",
                        "video_prompt": "@林小雨 抬头，中景，3 秒",
                        "character_ids": [char_id],
                        "character_stylings": [{"character_id": char_id, "styling_id": 1}],
                        "prop_ids": [prop_id],
                    },
                    {
                        "shot_number": 2,
                        "title": "摔门而去",
                        "duration": 10,
                        "description": "门关上。",
                        "video_prompt": "@深夜办公室 空镜，3 秒",
                        "character_ids": [],
                        "prop_ids": [],
                    },
                ],
            }
        )
        await session.commit()

        assert "写入 2 个" in msg
        boards = list(
            (await session.execute(select(Storyboard).order_by(Storyboard.storyboard_number)))
            .scalars()
            .all()
        )
        assert [b.storyboard_number for b in boards] == [1, 2]
        assert boards[0].title == "深夜加班"
        assert boards[0].scene_id == scene_id
        assert boards[0].status == "pending"

        links = list(
            (
                await session.execute(
                    select(StoryboardCharacter).where(
                        StoryboardCharacter.storyboard_id == boards[0].id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [(link.character_id, link.styling_id) for link in links] == [(char_id, 1)]

        props = list(
            (
                await session.execute(
                    select(StoryboardProp).where(StoryboardProp.storyboard_id == boards[0].id)
                )
            )
            .scalars()
            .all()
        )
        assert [link.prop_id for link in props] == [prop_id]


async def test_replace_and_restore_storyboard_versions(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """重拆前自动归档，恢复镜头及关联到新 ID，避免新旧版本互相覆盖。"""
    did, eid, char_id, _, prop_id = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_storyboards(
            {
                "replace_existing": True,
                "storyboards": [
                    {
                        "shot_number": 1,
                        "duration": 10,
                        "description": "旧镜头",
                        "video_prompt": "旧提示词",
                        "character_ids": [char_id],
                        "prop_ids": [prop_id],
                    }
                ],
            }
        )
        board = await session.scalar(select(Storyboard))
        assert board
        old_id = board.id
        board.video_url = "/static/old.mp4"
        await session.commit()

    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_storyboards(
            {
                "replace_existing": True,
                "storyboards": [
                    {
                        "shot_number": 1,
                        "duration": 8,
                        "description": "新镜头",
                        "video_prompt": "新提示词",
                        "character_ids": [],
                        "prop_ids": [],
                    }
                ],
            }
        )
        await session.commit()

        active = select(Storyboard).where(Storyboard.deleted_at.is_(None))
        boards = list(await session.scalars(active))
        assert len(boards) == 1
        assert boards[0].description == "新镜头"
        new_id = boards[0].id
        assert old_id != new_id
        context = json.loads(await tools.read_storyboard_context({}))
        assert [b["storyboard_id"] for b in context["existing_storyboards"]] == [new_id]
        assert (await tools.update_storyboard({"storyboard_id": old_id, "title": "x"})).startswith(
            "错误"
        )
    versions_url = f"/api/v1/storyboards/versions?episode_id={eid}"
    versions = (await client.get(versions_url)).json()["data"]
    assert len(versions) == 1 and versions[0]["count"] == 1
    endpoint = f"/api/v1/storyboards/versions/{versions[0]['id']}/restore"
    restored = await client.post(endpoint)
    assert restored.json()["data"] == {"episode_id": eid, "count": 1}
    rows = (await client.get(f"/api/v1/storyboards?episode_id={eid}")).json()["data"]
    assert len(rows) == 1
    assert rows[0]["id"] not in (old_id, new_id)
    assert rows[0]["video_url"] == "/static/old.mp4"
    assert rows[0]["character_ids"] == [char_id]
    assert rows[0]["prop_ids"] == [prop_id]
    assert len((await client.get(versions_url)).json()["data"]) == 2


async def test_save_storyboards_appends_when_not_replacing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """后续批次省略 replace_existing 时应追加，编号顺延不覆盖。"""
    did, eid, *_ = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_storyboards(
            {
                "replace_existing": True,
                "storyboards": [{"shot_number": 1, "duration": 9, "description": "第一"}],
            }
        )
        await tools.save_storyboards(
            {"storyboards": [{"shot_number": 2, "duration": 9, "description": "第二"}]}
        )
        await session.commit()

        total = await session.scalar(select(func.count()).select_from(Storyboard))
        assert total == 2


async def test_update_storyboard_only_touches_given_fields(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """只改传入字段，其余保持原值；可用 shot_number 定位。"""
    did, eid, char_id, _, prop_id = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_storyboards(
            {
                "replace_existing": True,
                "storyboards": [
                    {
                        "shot_number": 1,
                        "title": "原标题",
                        "duration": 12,
                        "description": "原描述",
                        "video_prompt": "原提示词",
                        "character_ids": [char_id],
                        "prop_ids": [prop_id],
                    }
                ],
            }
        )
        await session.commit()

    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        msg = await tools.update_storyboard(
            {"shot_number": 1, "video_prompt": "新提示词", "character_ids": []}
        )
        await session.commit()

        board = await session.scalar(select(Storyboard))
        assert board is not None
        assert board.video_prompt == "新提示词"
        assert board.title == "原标题"  # 未传的字段不能被动
        assert board.duration == 12
        assert "已更新" in msg
        # 关联被整体替换成空
        chars = await session.scalar(select(func.count()).select_from(StoryboardCharacter))
        props = await session.scalar(select(func.count()).select_from(StoryboardProp))
        assert (chars, props) == (0, 1)


async def test_update_storyboard_reports_missing_target(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """定位不到分镜时返回错误串，便于模型自行纠正。"""
    did, eid, *_ = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        msg = await tools.update_storyboard({"shot_number": 99, "title": "x"})
        assert msg.startswith("错误")


async def test_style_only_edit_keeps_character_and_prop_links(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """只修订造型时不删除出场角色和道具，重复的关联 ID 会去重。"""
    did, eid, cid, _, pid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_storyboards(
            {
                "storyboards": [
                    {
                        "description": "场景",
                        "character_ids": [cid, cid],
                        "prop_ids": [pid, pid],
                    }
                ]
            }
        )
        await tools.update_storyboard(
            {
                "shot_number": 1,
                "character_stylings": [{"character_id": cid, "styling_id": 1}],
            }
        )
        await session.commit()
        link = await session.scalar(select(StoryboardCharacter))
        assert link and link.character_id == cid and link.styling_id == 1
        assert await session.scalar(select(StoryboardProp.prop_id)) == pid


async def test_novel_to_shots_uses_episode_assets(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """驱动实际保存工具，核对跨集隔离、默认造型、光线、无时段去重和道具关联。"""
    did, _, _, _, _ = await _seed(session_factory)
    async with session_factory() as session:
        ep = Episode(drama_id=did, episode_number=2, title="第二集", content="小青发现一封信。")
        session.add(ep)
        await session.flush()
        tools = AgentTools(session, ep.id, did)
        assert "小青" in await tools.read_episode_script({})
        script = "## S01 | 内景 · 书房 | 白天\n小青打开信封。"
        await tools.save_script({"content": script})
        assert await tools.read_script_for_extraction({}) == script
        await tools.save_dedup_characters({"characters": [{"name": "小青", "styling": "绿裙"}]})
        await tools.save_dedup_scenes({"scenes": [{"location": "书房", "lighting": "侧光"}]})
        await tools.save_dedup_scenes({"scenes": [{"location": "书 房"}]})
        await tools.save_dedup_props({"props": [{"name": "信封"}]})
        context = json.loads(await tools.read_storyboard_context({}))
        assert [c["styling"] for c in context["characters"]] == ["绿裙"]
        assert [s["lighting"] for s in context["scenes"]] == ["侧光"]
        assert [p["name"] for p in context["props"]] == ["信封"]
        await tools.save_storyboards({"storyboards": [{
            "shot_number": 1, "description": "【镜头1】小青打开信封。",
            "video_prompt": "0-5秒：书房侧光，小青打开信封。", "duration": 5,
            "character_ids": [context["characters"][0]["id"]],
            "scene_id": context["scenes"][0]["id"], "prop_ids": [context["props"][0]["id"]],
        }]})
        board = await session.scalar(select(Storyboard).where(Storyboard.episode_id == ep.id))
        assert board and board.scene_id == context["scenes"][0]["id"]
        assert await session.scalar(select(StoryboardProp.prop_id)) == context["props"][0]["id"]
