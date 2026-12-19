"""prompt_generator 工具测试：读资产、保存最终提示词并自动注入项目视觉风格。"""

from __future__ import annotations

import json

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.tool_registry import EXPECTED_TOOLS
from app.agents.tools.agent_tools import (
    EXTRACTOR_TOOLS,
    PROMPT_GENERATOR_TOOLS,
    SCRIPT_REWRITER_TOOLS,
    STORYBOARD_TOOLS,
    AgentTools,
)
from app.models.asset import (
    Character,
    CharacterStyling,
    EpisodeCharacter,
    EpisodeScene,
    Prop,
    Scene,
)
from app.models.config import StylePreset
from app.models.drama import Drama, Episode


async def _seed(factory: async_sessionmaker[AsyncSession]) -> tuple[int, int]:
    """建剧集/分集/风格/角色(含造型卡)/场景/道具，返回 (drama_id, episode_id)。"""
    async with factory() as session:
        session.add(
            StylePreset(name="3D 动画", value="3d", prompt="3D 动画风格，柔和光影", sort_order=0)
        )
        drama = Drama(title="提示词测试剧", style="3d")
        session.add(drama)
        await session.flush()
        ep = Episode(drama_id=drama.id, episode_number=1, title="第一集", content="原文")
        session.add(ep)
        await session.flush()
        character = Character(
            drama_id=drama.id, name="林小雨", appearance="二十多岁，黑色短发，白色衬衫"
        )
        session.add(character)
        await session.flush()
        session.add(
            CharacterStyling(
                drama_id=drama.id, character_id=character.id, name="晚宴礼服", styling="黑色长裙"
            )
        )
        scene = Scene(
            drama_id=drama.id,
            episode_id=ep.id,
            location="厨房",
            time="夜",
            prompt="老式厨房",
            lighting="暖黄灯光",
        )
        session.add(scene)
        await session.flush()
        session.add(Prop(drama_id=drama.id, name="菜刀", description="旧菜刀"))
        await session.flush()
        session.add_all(
            [
                EpisodeCharacter(episode_id=ep.id, character_id=character.id),
                EpisodeScene(episode_id=ep.id, scene_id=scene.id),
            ]
        )
        await session.commit()
        return drama.id, ep.id


def test_agent_tools_cover_registry_names() -> None:
    """四个 Agent 暴露的工具并集恰好等于提示词注册表的 19 个名字。"""
    groups = (SCRIPT_REWRITER_TOOLS, EXTRACTOR_TOOLS, STORYBOARD_TOOLS, PROMPT_GENERATOR_TOOLS)
    all_tools = {
        str(item["function"]["name"])  # type: ignore[index]
        for group in groups
        for item in group
    }
    assert all_tools == set(EXPECTED_TOOLS)
    for item in PROMPT_GENERATOR_TOOLS:
        name = str(item["function"]["name"])  # type: ignore[index]
        assert name in EXPECTED_TOOLS


async def test_prompt_read_and_save_tools(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """读工具返回资产与造型卡；保存工具写入 final_prompt 并注入风格前缀。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        tools = AgentTools(session, eid, did, agent_type="prompt_generator")
        chars = json.loads(await tools.read_characters({}))
        assert chars[0]["name"] == "林小雨"
        assert chars[0]["stylings"][0]["name"] == "晚宴礼服"
        scenes = json.loads(await tools.read_scenes({}))
        props = json.loads(await tools.read_props({}))
        assert scenes[0]["location"] == "厨房"
        assert props[0]["name"] == "菜刀"

        msg = await tools.execute(
            "save_character_final_prompt",
            {"character_id": chars[0]["id"], "prompt": "正面半身，黑色短发"},
        )
        assert "已保存" in msg
        styling_id = chars[0]["stylings"][0]["styling_id"]
        assert "已保存" in await tools.execute(
            "save_character_styling_final_prompt",
            {"styling_id": styling_id, "prompt": "黑色长裙晚宴造型"},
        )
        assert "已保存" in await tools.execute(
            "save_scene_final_prompt",
            {"scene_id": scenes[0]["id"], "prompt": "无人的老式厨房空镜"},
        )
        assert "已保存" in await tools.execute(
            "save_prop_final_prompt",
            {"prop_id": props[0]["id"], "prompt": "白底旧菜刀单品"},
        )
        await session.commit()

    async with session_factory() as session:
        character = await session.get(Character, 1)
        assert character is not None
        assert character.final_prompt == ("3D 动画风格，柔和光影\n正面半身，黑色短发")
        styling = await session.get(CharacterStyling, 1)
        assert styling is not None and styling.final_prompt is not None
        scene = await session.get(Scene, 1)
        assert scene is not None and scene.final_prompt is not None
        prop = await session.get(Prop, 1)
        assert prop is not None and prop.final_prompt is not None

    async with session_factory() as session:
        tools = AgentTools(session, eid, did, agent_type="prompt_generator")
        # 重复保存不叠加风格前缀
        await tools.save_character_final_prompt(
            {"character_id": 1, "prompt": "3D 动画风格，柔和光影\n正面半身"}
        )
        await session.commit()
    async with session_factory() as session:
        character = await session.get(Character, 1)
        assert character is not None
        assert character.final_prompt.count("3D 动画风格") == 1


async def test_prompt_tool_rejects_invalid_target(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """跨剧集/缺失 id/空提示词返回错误串，由工具循环升级为 LLMError 回滚。"""
    did, eid = await _seed(session_factory)
    async with session_factory() as session:
        other = Drama(title="别的剧")
        session.add(other)
        await session.flush()
        foreign = Scene(drama_id=other.id, location="外景", time="日", prompt="x")
        session.add(foreign)
        await session.flush()
        foreign_id = foreign.id
        await session.commit()

    async with session_factory() as session:
        tools = AgentTools(session, eid, did, agent_type="prompt_generator")
        assert "错误" in await tools.execute(
            "save_scene_final_prompt", {"scene_id": foreign_id, "prompt": "空镜"}
        )
        assert "错误" in await tools.execute(
            "save_character_final_prompt", {"character_id": 9999, "prompt": "x"}
        )
        assert "错误" in await tools.execute(
            "save_prop_final_prompt", {"prop_id": 1, "prompt": "   "}
        )
        assert "未知工具" in await tools.execute("save_unknown", {})
        # 全部提示词工具都已接入 execute 分发
        for item in PROMPT_GENERATOR_TOOLS:
            name = str(item["function"]["name"])  # type: ignore[index]
            result = await tools.execute(name, {})
            assert not result.startswith("错误：未知工具"), name
