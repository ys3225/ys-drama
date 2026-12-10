"""Agent 工具落库测试：直接驱动工具，绕开 LLM 验证数据层正确性。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.tools.agent_tools import AgentTools, normalize_name
from app.models.asset import (
    Character,
    CharacterStyling,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
)
from app.models.drama import Drama, Episode


async def _seed(factory: async_sessionmaker[AsyncSession]) -> tuple[int, int]:
    """建测试剧集+分集，返回 (drama_id, episode_id)。"""
    async with factory() as session:
        drama = Drama(title="工具测试剧")
        session.add(drama)
        await session.flush()
        ep = Episode(drama_id=drama.id, episode_number=1, title="第一集", content="小说原文")
        session.add(ep)
        await session.flush()
        await session.commit()
        return drama.id, ep.id


def test_normalize_name() -> None:
    assert normalize_name("林小雨（主角）") == "林小雨"
    assert normalize_name("  张总  ") == "张总"
    assert normalize_name("小明(男主)") == "小明"


async def test_save_script(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """save_script 写入 script_content。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        script = "## S01 | 内景 · 客厅 | 夜\n小明：（微笑）你好。"
        msg = await tools.save_script({"content": script})
        await session.commit()
        assert "已保存" in msg
        ep = await session.get(Episode, eid)
        assert ep is not None and "S01" in (ep.script_content or "")


async def test_dedup_characters_and_link(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """角色按归一化名字去重（含括号别名复用），造型卡写入，关联当前集。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_dedup_characters(
            {
                "characters": [
                    {
                        "name": "林小雨（主角）",
                        "appearance": "二十多岁，眼神坚定",
                        "styling": "休闲装",
                        "stylings": [{"name": "晚宴礼服", "styling": "黑色长裙"}],
                    }
                ]
            }
        )
        await session.commit()

    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_dedup_characters(
            {"characters": [{"name": "林小雨", "appearance": "补充描写"}]}
        )
        await session.commit()

    async with session_factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Character).where(Character.drama_id == did)
        )
        assert count == 1, f"应只有 1 个角色，实际 {count}"
        stylings = (
            await session.execute(
                select(CharacterStyling).where(CharacterStyling.drama_id == did)
            )
        ).scalars().all()
        assert len(stylings) == 1 and stylings[0].name == "晚宴礼服"
        links = (
            await session.execute(
                select(EpisodeCharacter).where(EpisodeCharacter.episode_id == eid)
            )
        ).scalars().all()
        assert len(links) == 1


async def test_dedup_scenes_and_props(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """场景按地点+时间段去重，道具按名字去重，均关联当前集。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_dedup_scenes(
            {
                "scenes": [
                    {
                        "location": "咖啡厅",
                        "time": "黄昏",
                        "prompt": "落地窗",
                        "lighting": "暖光",
                    },
                    {
                        "location": "咖啡厅",
                        "time": "深夜",
                        "prompt": "空荡",
                        "lighting": "冷光",
                    },
                ]
            }
        )
        await tools.save_dedup_props(
            {"props": [{"name": "旧怀表", "type": "装饰", "description": "铜质，有磨损"}]}
        )
        await session.commit()

    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        await tools.save_dedup_scenes(
            {"scenes": [{"location": " 咖啡厅 ", "time": "黄昏", "prompt": "重复"}]}
        )
        await tools.save_dedup_props({"props": [{"name": "旧怀表", "description": "重复"}]})
        await session.commit()

    async with session_factory() as session:
        scenes = (await session.execute(select(Scene).where(Scene.drama_id == did))).scalars().all()
        assert len(scenes) == 2, f"应 2 个场景（黄昏/深夜），实际 {len(scenes)}"
        props = (await session.execute(select(Prop).where(Prop.drama_id == did))).scalars().all()
        assert len(props) == 1, f"应 1 个道具，实际 {len(props)}"
        scene_links = (
            await session.execute(
                select(EpisodeScene).where(EpisodeScene.episode_id == eid)
            )
        ).scalars().all()
        prop_links = (
            await session.execute(
                select(EpisodeProp).where(EpisodeProp.episode_id == eid)
            )
        ).scalars().all()
        assert len(scene_links) == 2 and len(prop_links) == 1


async def test_empty_props_ok(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """没有道具时传空数组，不应报错也不应写入。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did)
        msg = await tools.save_dedup_props({"props": []})
        await session.commit()
        assert "新增 0" in msg
