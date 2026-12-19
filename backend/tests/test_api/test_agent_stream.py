"""离线验证真实的 Agent 图、工具、SSE 与数据库提交边界。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import agent
from app.core.security import encrypt_secret
from app.models.asset import Character, Scene
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.services import llm_client
from app.services.script_versions import ScriptConflictError, save_script_version

ORIGINAL = "原始剧本\n\n  第二行"
REVISED = "## S01\n\n小花：你好。\n"


@pytest.fixture
async def prepared(
    session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> list[dict]:
    """SSE worker 使用临时库，模型仅返回测试指定的离线响应。"""
    monkeypatch.setattr(agent, "AsyncSessionLocal", session_factory)
    async with session_factory() as session:
        session.add(Drama(id=1, title="测试剧"))
        for i in (1, 2):
            session.add(
                Episode(
                    id=i,
                    episode_number=i,
                    drama_id=1,
                    title=f"第{i}集",
                    content="原文",
                    script_content=ORIGINAL,
                )
            )
        session.add(
            AIServiceConfig(
                service_type="text",
                name="本地模拟",
                provider="ark",
                base_url="https://ark.cn-beijing.volces.com/api/v3",
                model="mock",
                api_key=encrypt_secret("local-only"),
                is_active=True,
            )
        )
        await session.commit()

    responses: list[dict] = []

    def reply(request: httpx.Request) -> httpx.Response:
        if not responses:
            raise httpx.ReadTimeout("simulated timeout", request=request)
        return httpx.Response(200, json={"choices": [{"message": responses.pop(0)}]})

    def make_client(timeout: httpx.Timeout) -> AsyncClient:
        return AsyncClient(transport=httpx.MockTransport(reply), timeout=timeout)

    monkeypatch.setattr(
        llm_client, "httpx", SimpleNamespace(AsyncClient=make_client, Timeout=httpx.Timeout)
    )
    return responses


def _save(content: str) -> dict:
    """模拟模型调用 save_script。"""
    return {
        "tool_calls": [
            {
                "id": "1",
                "type": "function",
                "function": {
                    "name": "save_script",
                    "arguments": json.dumps({"content": content}),
                },
            }
        ]
    }


def test_sse_preserves_multiline_spaces_and_blank_lines() -> None:
    """数据中即使包含空行和 event 字样，也只能生成一个事件。"""
    assert agent._sse("token", " 甲 \r\n\r\nevent: done\n") == (
        "event: token\ndata:  甲 \ndata: \ndata: event: done\ndata: \n\n"
    )


async def test_rewrite_commit_and_restore(client: AsyncClient, prepared: list[dict]) -> None:
    """保留工具正文和旧版本，拒绝读取另一集历史，恢复操作本身也可撤销。"""
    prepared.extend([_save(REVISED), {"content": "已保存。\n\n查看详情"}])
    response = await client.post("/api/v1/agent/rewrite-script", json={"episode_id": 1})
    assert "event: done\ndata: 已保存。\ndata: \ndata: 查看详情" in response.text
    url = "/api/v1/episodes/1"
    assert (await client.get(url)).json()["data"]["script_content"] == REVISED
    versions = (await client.get(f"{url}/script-versions")).json()["data"]
    assert versions["total"] == 1
    version_id = versions["items"][0]["id"]
    detail = (await client.get(f"{url}/script-versions/{version_id}")).json()["data"]
    assert detail["script_content"] == ORIGINAL
    denied = await client.get(f"/api/v1/episodes/2/script-versions/{version_id}")
    assert denied.status_code == 404
    for _ in range(2):
        saved = await client.put(url, json={"script_content": detail["script_content"]})
        assert saved.json()["data"]["script_content"] == ORIGINAL
    assert (await client.get(f"{url}/script-versions")).json()["data"]["total"] == 2


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        ([{"content": "直接回答"}], "模型未完成保存"),
        ([_save("   ")], "改写结果为空"),
        ([_save(REVISED)], "模型响应超时"),
    ],
)
async def test_rewrite_failure_rolls_back(
    client: AsyncClient, prepared: list[dict], replies: list[dict], message: str
) -> None:
    """漏存、空正文和写入后超时均不替换原剧本，不生成伪成功事件或快照。"""
    prepared.extend(replies)
    response = await client.post("/api/v1/agent/rewrite-script", json={"episode_id": 1})
    assert f"event: error\ndata: {message}" in response.text
    assert "event: done" not in response.text
    url = "/api/v1/episodes/1"
    assert (await client.get(url)).json()["data"]["script_content"] == ORIGINAL
    assert (await client.get(f"{url}/script-versions")).json()["data"]["total"] == 0


async def test_rewrite_preserves_concurrent_edit(
    session_factory: async_sessionmaker[AsyncSession], prepared: list[dict]
) -> None:
    """晚到的改写结果不得覆盖另一会话已保存的人工校对。"""
    async with session_factory() as slow, session_factory() as fast:
        source = await slow.get(Episode, 1)
        edited = await fast.get(Episode, 1)
        assert source and edited
        await save_script_version(fast, edited, "校对结果")
        await fast.commit()
        with pytest.raises(ScriptConflictError):
            await save_script_version(slow, source, "过期改写")


async def test_disconnect_rolls_back_pending_script_and_history(
    client: AsyncClient,
    prepared: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """流在工具已写入、模型尚未完成时中断，正文和版本历史均不应提交。"""
    started = asyncio.Event()

    async def interrupted_run(session: AsyncSession, **kwargs: object) -> str:
        episode = await session.get(Episode, 1)
        assert episode is not None
        await save_script_version(session, episode, REVISED)
        started.set()
        await asyncio.Event().wait()
        return "不应完成"

    monkeypatch.setattr(agent, "run_agent_stream", interrupted_run)
    response = await agent._stream_agent(1, None, "zh", "script_rewriter", [], "改写")
    stream = response.body_iterator
    async with asyncio.timeout(5):
        assert "event: node" in await anext(stream)
        await started.wait()
        await stream.aclose()
    url = "/api/v1/episodes/1"
    assert (await client.get(url)).json()["data"]["script_content"] == ORIGINAL
    assert (await client.get(f"{url}/script-versions")).json()["data"]["total"] == 0


async def test_storyboard_uses_episode_video_config(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    prepared: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """分镜默认使用本集配置，显式指定优先，配置失效时拒绝静默切换。"""
    async with session_factory() as session:
        for provider in ("ark", "mock"):
            session.add(
                AIServiceConfig(
                    id=2 if provider == "ark" else 3,
                    name=provider,
                    provider=provider,
                    service_type="video",
                    model=f"video-{provider}",
                    base_url="https://ark.cn-beijing.volces.com/api/v3",
                    api_key=encrypt_secret("local-only"),
                    is_active=True,
                    is_default=provider == "mock",
                )
            )
        episode = await session.get(Episode, 1)
        assert episode is not None
        episode.video_config_id = 2
        await session.commit()
    run = AsyncMock(return_value="ok")
    monkeypatch.setattr(agent, "run_agent_stream", run)
    url = "/api/v1/agent/break-storyboards"
    response = await client.post(url, json={"episode_id": 1})
    assert response.status_code == 200
    assert "video-ark" in run.call_args.kwargs["user_instruction"]
    assert "4-12 秒" in run.call_args.kwargs["user_instruction"]
    response = await client.post(url, json={"episode_id": 1, "video_config_id": 3})
    assert response.status_code == 200
    assert "video-mock" in run.call_args.kwargs["user_instruction"]
    response = await client.post(url, json={"episode_id": 1, "video_config_id": 404})
    assert response.status_code == 422
    assert run.await_count == 2


@pytest.mark.parametrize("sequence,target", [([1], None), ([1, 1], None), ([2, 1], None),
                                              ([1, 2], 10), ([1, 2], 15)])
async def test_storyboard_batches_cover_script_or_restore(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession],
    prepared: list[dict], sequence: list[int], target: int | None,
) -> None:
    from app.models.asset import Storyboard

    async with session_factory() as session:
        ep = await session.get(Episode, 1)
        assert ep
        ep.script_content = "## S01 | 后厨\n切菜。\n## S02 | 后厨\n装盘。"
        session.add(Storyboard(episode_id=1, storyboard_number=1, title="旧分镜"))
        await session.commit()
    for index, scene in enumerate(sequence, start=1):
        args = {"replace_existing": index == 1, "storyboards": [{
            "shot_number": index, "duration": 5, "script_scene": scene,
            "description": "刀落下", "video_prompt": "0-5秒 菜刀切菜",
            "image_prompt": "木板", "result": "刀停住",
        }]}
        prepared.append({"tool_calls": [{"id": str(index), "type": "function", "function": {
            "name": "save_storyboards", "arguments": json.dumps(args),
        }}]})
    prepared.append({"content": "完成"})
    res = await client.post("/api/v1/agent/break-storyboards",
                            json={"episode_id": 1, "target_duration": target})
    rows = (await client.get("/api/v1/storyboards?episode_id=1")).json()["data"]
    if sequence == [1, 2] and target == 10:
        assert "event: done" in res.text, res.text
        assert [b["script_scene"] for b in rows] == sequence
    else:
        assert "event: error" in res.text and "保留旧分镜" in res.text
        assert [b["title"] for b in rows] == ["旧分镜"]


async def test_flash_reminds_once_after_read_only(
    session_factory: async_sessionmaker[AsyncSession], prepared: list[dict], client: AsyncClient,
) -> None:
    async with session_factory() as session:
        config = await session.get(AIServiceConfig, 1)
        assert config
        config.model = "glm-4.5-flash"
        await session.commit()
    prepared.extend([
        {"tool_calls": [{"id": "read", "function": {
            "name": "read_storyboard_context", "arguments": "{}",
        }}]},
        {"content": "口头完成"},
        {"content": "仍未保存"},
    ])
    res = await client.post("/api/v1/agent/break-storyboards", json={"episode_id": 1})
    assert not prepared and "缺少 save_storyboards" in res.text


async def test_generate_prompts_stream_saves_final_prompts(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    prepared: list[dict],
) -> None:
    """prompt_generator 新端点：通过 SSE 跑图，保存角色/场景最终提示词。"""
    async with session_factory() as session:
        character = Character(drama_id=1, name="小花", appearance="短发少女")
        scene = Scene(
            drama_id=1, episode_id=1, location="厨房", time="夜", prompt="老式厨房"
        )
        session.add_all([character, scene])
        await session.commit()
        character_id, scene_id = character.id, scene.id

    prepared.extend(
        [
            {
                "tool_calls": [
                    {
                        "id": "1",
                        "type": "function",
                        "function": {
                            "name": "save_character_final_prompt",
                            "arguments": json.dumps(
                                {"character_id": character_id, "prompt": "正面半身定妆照"}
                            ),
                        },
                    },
                    {
                        "id": "2",
                        "type": "function",
                        "function": {
                            "name": "save_scene_final_prompt",
                            "arguments": json.dumps(
                                {"scene_id": scene_id, "prompt": "无人厨房空镜"}
                            ),
                        },
                    },
                ]
            },
            {"content": "提示词已生成"},
        ]
    )
    response = await client.post(
        "/api/v1/agent/generate-prompts",
        json={"episode_id": 1, "instruction": f"角色 {character_id}、场景 {scene_id}"},
    )
    assert "event: done\ndata: 提示词已生成" in response.text, response.text
    assert not prepared

    async with session_factory() as session:
        saved_char = await session.get(Character, character_id)
        saved_scene = await session.get(Scene, scene_id)
        assert saved_char is not None and saved_char.final_prompt == "正面半身定妆照"
        assert saved_scene is not None and saved_scene.final_prompt == "无人厨房空镜"


async def test_generate_prompts_without_save_rolls_back(
    client: AsyncClient, prepared: list[dict]
) -> None:
    """只读不存时校验节点拦截，不返回 done。"""
    prepared.extend(
        [
            {
                "tool_calls": [
                    {
                        "id": "read",
                        "type": "function",
                        "function": {"name": "read_characters", "arguments": "{}"},
                    }
                ]
            },
            {"content": "口头生成完毕"},
        ]
    )
    response = await client.post(
        "/api/v1/agent/generate-prompts", json={"episode_id": 1}
    )
    assert "模型未保存任何提示词" in response.text
    assert "event: done" not in response.text
