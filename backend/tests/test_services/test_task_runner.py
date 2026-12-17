"""任务执行器测试：状态机 + 落盘 + 资产入库 + 实体回填。

用 mock 适配器跑真实的 run_task 全流程（不打桩内部函数），
这样才能证明"创建 → 认领 → 提交 → 落盘 → 写资产 → 回填实体"真的连得上。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.base import ProviderError
from app.agents.tools.agent_tools import AgentTools
from app.config import settings
from app.core.security import encrypt_secret
from app.models.asset import Character, Storyboard
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.models.task import Asset, SysTask
from app.services import task_runner
from app.services.task_queue import TaskQueue
from app.services.task_runner import poll_interval, run_task


@pytest.fixture
def runner_env(
    tmp_path: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """把执行器指向临时库与临时存储目录，避免碰开发数据。"""
    monkeypatch.setattr(settings, "STORAGE_PATH", str(tmp_path / "static"))
    monkeypatch.setattr(settings, "TASK_TIMEOUT_SECONDS", 30)
    monkeypatch.setattr(task_runner, "AsyncSessionLocal", session_factory)
    return tmp_path


async def _seed(
    factory: async_sessionmaker[AsyncSession],
    *,
    kind: str = "image",
    params: dict[str, object] | None = None,
    config_id: int | None = None,
    with_config: bool = True,
) -> tuple[int, int, int, int | None]:
    """建剧集/角色/(分镜)/配置/任务，返回 (task, character, drama, storyboard)。"""
    async with factory() as session:
        drama = Drama(title="执行器测试剧")
        session.add(drama)
        await session.flush()
        character = Character(drama_id=drama.id, name="角色A")
        session.add(character)
        episode = Episode(drama_id=drama.id, episode_number=1, title="第一集")
        session.add(episode)
        await session.flush()
        storyboard = Storyboard(episode_id=episode.id, storyboard_number=1, video_prompt="推近")
        session.add(storyboard)
        await session.flush()

        if with_config:
            config = AIServiceConfig(
                service_type=kind,
                provider="mock",
                name=f"mock-{kind}",
                base_url="http://127.0.0.1:9/v3",
                api_key=encrypt_secret("mock-key"),
                model="mock-model",
                is_active=True,
                is_default=True,
            )
            session.add(config)
            await session.flush()
            config_id = config.id

        task = SysTask(
            type=kind,
            status="processing",
            stage="queued",
            config_id=config_id,
            prompt="年轻设计师，短发，米色风衣",
            drama_id=drama.id,
            character_id=character.id,
            storyboard_id=storyboard.id if kind == "video" else None,
            params=params if params is not None else {"attempt": 0},
        )
        session.add(task)
        await session.commit()
        return task.id, character.id, drama.id, storyboard.id


async def _task(factory: async_sessionmaker[AsyncSession], task_id: int) -> SysTask:
    async with factory() as session:
        row = await session.get(SysTask, task_id)
        assert row is not None
        return row


async def test_image_task_end_to_end(
    runner_env: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """生图：完成后状态、文件、资产、角色图片字段四件事都要对。"""
    task_id, character_id, _, _ = await _seed(session_factory)
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "completed"
    assert task.stage == "completed"
    assert task.local_path == f"generated/image/{task_id}-r0.png"
    assert (runner_env / "static" / (task.local_path or "")).is_file()

    async with session_factory() as session:
        asset = await session.scalar(select(Asset).where(Asset.image_gen_id == task_id))
        assert asset is not None
        assert asset.type == "image"
        assert asset.url == f"/static/{task.local_path}"
        assert asset.file_size and asset.file_size > 0
        assert asset.width == 640 and asset.height == 360
        assert (asset.details or {}).get("provider") == "mock"

        character = await session.get(Character, character_id)
        assert character is not None
        assert character.image_url == asset.url


async def test_video_task_end_to_end(
    runner_env: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """生视频：落 mp4、资产类型为 video、分镜 video_url 被回填。"""
    task_id, _, _, storyboard_id = await _seed(session_factory, kind="video")
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "completed"
    assert (task.local_path or "").endswith(".mp4")
    assert (runner_env / "static" / (task.local_path or "")).is_file()

    async with session_factory() as session:
        asset = await session.scalar(select(Asset).where(Asset.video_gen_id == task_id))
        assert asset is not None and asset.type == "video"
        storyboard = await session.get(Storyboard, storyboard_id or 0)
        assert storyboard is not None
        assert storyboard.video_url == asset.url


async def test_missing_config_marks_failed(
    runner_env: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """没有可用配置时给出 CONFIG_MISSING，而不是静默失败。"""
    task_id, _, _, _ = await _seed(session_factory, with_config=False)
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "failed"
    assert task.error_code == "CONFIG_MISSING"
    assert task.error_msg


async def test_completed_task_is_not_rerun(
    runner_env: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """认领是幂等的：已完成任务再跑一次不应重复落盘/重复计费。"""
    task_id, _, _, _ = await _seed(session_factory)
    await run_task(task_id)
    first = await _task(session_factory, task_id)

    await run_task(task_id)
    second = await _task(session_factory, task_id)
    assert second.status == "completed"
    assert second.completed_at == first.completed_at

    async with session_factory() as session:
        assets = list(
            (await session.execute(select(Asset).where(Asset.image_gen_id == task_id)))
            .scalars()
            .all()
        )
        assert len(assets) == 1


async def test_retry_count_goes_into_filename(
    runner_env: Path, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """重试产物必须与上一次区分开，不能覆盖。"""
    task_id, _, _, _ = await _seed(session_factory, params={"attempt": 1})
    await run_task(task_id)
    task = await _task(session_factory, task_id)
    assert task.local_path == f"generated/image/{task_id}-r1.png"


def test_poll_ladder_follows_plan() -> None:
    """前 6 次 5s → 10s → 3 分钟后 15s。"""
    assert poll_interval(1, 0) == 5
    assert poll_interval(6, 25) == 5
    assert poll_interval(7, 60) == 10
    assert poll_interval(10, 179) == 10
    assert poll_interval(11, 181) == 15


def test_channel_key_falls_back_to_unknown_provider() -> None:
    """provider 为空时不能猜成 ark：否则脏任务会白占方舟的并发额度。"""
    from app.services.task_queue import channel_key

    class _Task:
        type = "image"
        provider = None
        config_id = 2

    assert channel_key(_Task()) == "image:unknown:2"  # type: ignore[arg-type]

    class _Mock(_Task):
        provider = "mock"

    assert channel_key(_Mock()) == "image:mock:2"  # type: ignore[arg-type]


# ---------- 走 HTTP 层：验证适配器与执行器的集成 ----------


def _ark_handler(record: list[tuple[str, str]], *, poll_times: int = 2) -> object:
    """构造方舟假响应：生图直出 url；生视频先 queued 再 succeeded。"""
    import httpx

    state = {"polls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        record.append((request.method, request.url.path))
        path = request.url.path
        if path.endswith("images/generations"):
            return httpx.Response(200, json={"data": [{"url": "https://p9.byteimg.com/a.png"}]})
        if path.endswith("contents/generations/tasks"):
            return httpx.Response(200, json={"id": "cgt-1"})
        state["polls"] += 1
        if state["polls"] < poll_times:
            return httpx.Response(200, json={"status": "running"})
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "content": {"video_url": "https://p9.byteimg.com/v.mp4"},
            },
        )

    return handler


async def _seed_ark(factory: async_sessionmaker[AsyncSession], kind: str) -> tuple[int, int]:
    async with factory() as session:
        drama = Drama(title="ark 集成剧")
        session.add(drama)
        await session.flush()
        character = Character(drama_id=drama.id, name="角色A")
        session.add(character)
        episode = Episode(drama_id=drama.id, episode_number=1, title="第一集")
        session.add(episode)
        await session.flush()
        storyboard = Storyboard(episode_id=episode.id, storyboard_number=1)
        session.add(storyboard)
        config = AIServiceConfig(
            service_type=kind,
            provider="ark",
            name=f"ark-{kind}",
            base_url="https://ark.cn-beijing.volces.com/api/v3",
            api_key=encrypt_secret("ark-key"),
            model=f"{kind}-model",
            is_active=True,
            is_default=True,
        )
        session.add(config)
        await session.flush()
        task = SysTask(
            type=kind,
            status="processing",
            config_id=config.id,
            prompt="测试提示词",
            drama_id=drama.id,
            character_id=character.id,
            storyboard_id=storyboard.id if kind == "video" else None,
            params={"attempt": 0},
        )
        session.add(task)
        await session.commit()
        return task.id, storyboard.id


@pytest.fixture
def ark_env(
    runner_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str]]:
    """把执行器的 HTTP 客户端换成 MockTransport，并让下载走本地假实现。

    - 轮询间隔设为 0，避免测试真的等 5 秒
    - download_media 打桩为"写一张真 PNG"，因为 TLS 与域名白名单不属于本测试范围
    """
    import httpx

    from app.services import task_runner as runner

    record: list[tuple[str, str]] = []
    monkeypatch.setattr(settings, "VIDEO_POLL_FIRST_SECONDS", 0)
    monkeypatch.setattr(settings, "VIDEO_POLL_MID_SECONDS", 0)

    def fake_client(self: object, base_url: str, api_key: str) -> httpx.AsyncClient:
        del self, base_url
        assert api_key == "ark-key"  # 证明 Key 确实从配置解密后带上了
        return httpx.AsyncClient(
            transport=httpx.MockTransport(_ark_handler(record)),  # type: ignore[arg-type]
            base_url="https://ark.cn-beijing.volces.com/api/v3/",
        )

    async def fake_download(url: str, destination: Path, kind: str = "image") -> int:
        from app.adapters.mock_media import write_png

        del url, kind
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_png(destination, 1)
        return destination.stat().st_size

    monkeypatch.setattr(runner.TaskRunner, "_client", fake_client)
    monkeypatch.setattr(runner, "download_media", fake_download)
    return record


async def test_ark_image_flow_over_http(
    ark_env: list[tuple[str, str]], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """生图：一次 POST → 解析 url → 下载落盘 → 完成。"""
    task_id, _ = await _seed_ark(session_factory, "image")
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "completed"
    assert task.result_url == "https://p9.byteimg.com/a.png"
    assert [m for m, _ in ark_env] == ["POST"]
    assert ark_env[0][1].endswith("images/generations")


async def test_ark_video_flow_polls_until_success(
    ark_env: list[tuple[str, str]], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """生视频：POST 拿任务号 → 轮询 running/running/succeeded → 完成。"""
    task_id, _ = await _seed_ark(session_factory, "video")
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "completed"
    assert task.task_id == "cgt-1"
    assert task.result_url == "https://p9.byteimg.com/v.mp4"
    methods = [m for m, _ in ark_env]
    assert methods == ["POST", "GET", "GET"]
    assert ark_env[1][1].endswith("contents/generations/tasks/cgt-1")


async def test_ark_error_is_mapped_to_task_failure(
    runner_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """供应商 429+额度错误要落成 QUOTA_EXCEEDED，而不是"未知失败"。"""
    import httpx

    from app.services import task_runner as runner

    def fake_client(self: object, base_url: str, api_key: str) -> httpx.AsyncClient:
        del self, base_url, api_key

        def handler(request: httpx.Request) -> httpx.Response:
            del request
            return httpx.Response(429, json={"error": {"code": "SetLimitExceeded"}})

        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://ark.test/api/v3/",
        )

    monkeypatch.setattr(runner.TaskRunner, "_client", fake_client)
    task_id, _ = await _seed_ark(session_factory, "image")
    await run_task(task_id)

    task = await _task(session_factory, task_id)
    assert task.status == "failed"
    assert task.error_code == "QUOTA_EXCEEDED"
    assert "额度" in (task.error_msg or "")


def test_media_options_merge_config_and_task() -> None:
    """配置级参数打底、任务级覆盖：两边都得进适配器。

    早期版本只从任务 params 取参数，设置页「额外参数」填的 resolution/ratio
    根本没到适配器（等于死字段），这个测试就是防它再退化回去。
    """
    config_options = {
        "resolution": "1080p",
        "ratio": "16:9",
        "param_style": "body",
        "with_audio": True,
        "unrelated": "ignored",
    }
    params = {"resolution": "720p", "attempt": 0}

    merged = task_runner.media_options(config_options, params)

    assert merged["resolution"] == "720p"  # 任务级优先
    assert merged["ratio"] == "16:9"  # 配置级兜底
    assert merged["param_style"] == "body"
    assert merged["with_audio"] is True  # 智谱视频音效开关不能被白名单挡掉
    assert "unrelated" not in merged  # 白名单之外不往下传
    assert "attempt" not in merged


def test_media_duration_prefers_task_then_config() -> None:
    """duration 任务级优先，配置级兜底——调试期靠配置级固定跑便宜档。

    适配器把 duration 当独立字段（要算 `--duration` 开关的字符预算），
    所以它不在 media_options 白名单里，必须单独合并，否则设置页写
    `{"duration": 4}` 会静默失效。
    """
    assert task_runner.media_duration({"duration": 4}, {}) == 4
    assert task_runner.media_duration({"duration": 4}, {"duration": 8}) == 8
    assert task_runner.media_duration({}, {}) is None
    # 字符串/布尔等脏值不认，回落给适配器默认值，避免把 "5" 传成非数字
    assert task_runner.media_duration({"duration": "4"}, {}) is None
    assert task_runner.media_duration({}, {"duration": True}) is None


async def test_only_one_worker_can_claim_same_task(
    ark_env: list[tuple[str, str]], session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """同一个任务号意外入队两次，仍然只会提交一次。"""
    task_id, _ = await _seed_ark(session_factory, "image")
    await asyncio.gather(run_task(task_id), run_task(task_id))
    assert [method for method, _ in ark_env] == ["POST"]
    assert (await _task(session_factory, task_id)).status == "completed"


async def test_queue_reopens_after_lifespan_shutdown() -> None:
    """同一进程重新启动时能重开队列。"""
    queue = TaskQueue()
    await queue.stop()
    assert queue.closed
    queue.start()
    assert not queue.closed


async def test_retry_download_never_resubmits(
    client: AsyncClient,
    ark_env: list[tuple[str, str]],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """下载失败后只重复下载；已付费任务号和轮询次数保留。"""
    task_id, _ = await _seed_ark(session_factory, "video")

    async def fail_download(url: str, destination: Path, kind: str = "image") -> int:
        raise ProviderError("PROVIDER_DOWNLOAD", "模拟下载失败")

    with monkeypatch.context() as scope:
        scope.setattr(task_runner, "download_media", fail_download)
        await run_task(task_id)
    failed = await _task(session_factory, task_id)
    assert failed.error_code == "PROVIDER_DOWNLOAD"
    response = await client.post(f"/api/v1/tasks/{task_id}/retry")
    assert response.status_code == 201
    await run_task(task_id)
    task = await _task(session_factory, task_id)
    assert task.status == "completed" and task.task_id == failed.task_id == "cgt-1"
    assert task.poll_attempts == failed.poll_attempts == 2
    assert [method for method, _ in ark_env] == ["POST", "GET", "GET"]


async def test_late_video_does_not_attach_after_replacement(
    ark_env: list[tuple[str, str]],
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """视频在下载期间整集重拆，结果保留在素材库，不能修改旧版或当前镜头。"""
    task_id, board_id = await _seed_ark(session_factory, "video")
    download = task_runner.download_media

    async def replace_during_download(url: str, destination: Path, kind: str = "image") -> int:
        async with session_factory() as session:
            board = await session.get(Storyboard, board_id)
            assert board
            episode = await session.get(Episode, board.episode_id)
            assert episode
            tools = AgentTools(session, board.episode_id, episode.drama_id)
            await tools.save_storyboards(
                {
                    "replace_existing": True,
                    "storyboards": [{"description": "新分镜"}],
                }
            )
            await session.commit()
        return await download(url, destination, kind)

    monkeypatch.setattr(task_runner, "download_media", replace_during_download)
    await run_task(task_id)
    task = await _task(session_factory, task_id)
    assert task.status == "completed" and task.stage == "archived"
    async with session_factory() as session:
        boards = list(await session.scalars(select(Storyboard)))
        assert len(boards) == 2 and all(not b.video_url for b in boards)
        assert await session.scalar(select(Asset).where(Asset.video_gen_id == task_id))
