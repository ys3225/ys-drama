"""分镜工具落库测试：绕开 LLM 直接驱动工具，验证数据层正确性。

覆盖三件事：
    1. read_storyboard_context 能读到剧本/角色（含造型卡）/场景/道具
    2. save_storyboards 的 shot_number → storyboard_number 映射、角色道具关联、
       replace_existing 清空旧分镜（整集重拆不留旧镜头）
    3. update_storyboard 只改传入字段，关联可整体替换
"""

from __future__ import annotations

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
    import json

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
            (
                await session.execute(
                    select(Storyboard).order_by(Storyboard.storyboard_number)
                )
            )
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


async def test_save_storyboards_replace_existing_clears_old(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """整集重拆必须清掉旧分镜与旧关联，否则会残留上一版镜头。"""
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

        boards = list((await session.execute(select(Storyboard))).scalars().all())
        assert len(boards) == 1
        assert boards[0].description == "新镜头"
        # 旧关联必须一起清掉
        chars = await session.scalar(
            select(func.count()).select_from(StoryboardCharacter)
        )
        props = await session.scalar(select(func.count()).select_from(StoryboardProp))
        assert (chars, props) == (0, 0)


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
