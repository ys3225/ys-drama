"""断点恢复细化 + 通道限速 + 限流重试的测试（阶段 6 打磨）。

覆盖的三件事，都是"重启/被限流"这种真实事故路径：
    1. 轮询阶梯与轮询次数落库，重启后不回到 5 秒一次
    2. 启动恢复的三条分岔：续跑 / 提交状态未知 / 超龄不接管
    3. 429 才自动重试，计费的 POST 遇到 5xx 绝不盲重试
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import encrypt_secret
from app.models.asset import Character, Storyboard
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.models.task import SysTask
from app.services import task_runner
from app.services.media_probe import MediaInfo
from app.services.task_queue import ChannelRateLimiter
from app.services.task_runner import (
    TaskRunner,
    parse_iso,
    retry_delay,
    run_task,
    should_retry,
)

resume_interrupted = TaskRunner.resume_interrupted

# ---------- 公共夹具 ----------


@pytest.fixture
def recovery_env(
    tmp_path: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """执行器指向临时库与临时存储，并把重试退避归零（测试不等真实秒数）。"""
    monkeypatch.setattr(settings, "STORAGE_PATH", str(tmp_path / "static"))
    monkeypatch.setattr(settings, "TASK_TIMEOUT_SECONDS", 60)
    monkeypatch.setattr(settings, "PROVIDER_RETRY_BACKOFF_SECONDS", 0.0)
    monkeypatch.setattr(task_runner, "AsyncSessionLocal", session_factory)
    return tmp_path


def _iso_ago(seconds: float) -> str:
    """构造"多少秒之前"的 ISO 时间串（库里时间列就是字符串）。"""
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


async def _seed_task(
    factory: async_sessionmaker[AsyncSession],
    *,
    kind: str = "video",
    status: str = "processing",
    remote_task_id: str | None = None,
    poll_attempts: int = 0,
    created_at: str | None = None,
    result_url: str | None = None,
) -> int:
    """建一条带 ark 配置的任务，返回 task_id。"""
    async with factory() as session:
        drama = Drama(title="恢复测试剧")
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
            base_url="https://ark.test/api/v3",
            api_key=encrypt_secret("ark-key"),
            model=f"{kind}-model",
            is_active=True,
            is_default=True,
        )
        session.add(config)
        await session.flush()
        task = SysTask(
            type=kind,
            status=status,
            stage="queued",
            config_id=config.id,
            prompt="测试提示词",
            drama_id=drama.id,
            character_id=character.id,
            storyboard_id=storyboard.id if kind == "video" else None,
            task_id=remote_task_id,
            result_url=result_url,
            poll_attempts=poll_attempts,
            params={"attempt": 0},
            created_at=created_at or _iso_ago(0),
        )
        session.add(task)
        await session.commit()
        return task.id


async def _reload(factory: async_sessionmaker[AsyncSession], task_id: int) -> SysTask:
    async with factory() as session:
        row = await session.get(SysTask, task_id)
        assert row is not None
        return row


def _patch_transport(
    monkeypatch: pytest.MonkeyPatch, handler: object, record: list[str] | None = None
) -> list[str]:
    """把执行器的 HTTP 客户端换成假实现，返回请求记录列表。"""
    calls: list[str] = record if record is not None else []

    def fake_client(self: object, base_url: str, api_key: str) -> httpx.AsyncClient:
        del self, base_url, api_key
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
            base_url="https://ark.test/api/v3/",
        )

    monkeypatch.setattr(TaskRunner, "_client", fake_client)
    return calls


def _patch_download(monkeypatch: pytest.MonkeyPatch) -> None:
    """下载与探测都打桩：本测试关心状态机与阶梯，不关心真的写 mp4。"""

    async def fake_download(url: str, destination: Path, kind: str = "image") -> int:
        from app.adapters.mock_media import write_png

        del url, kind
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_png(destination, 1)
        return destination.stat().st_size

    async def fake_probe(path: Path) -> MediaInfo:
        del path
        return MediaInfo(width=1280, height=720, duration=5.0, format="mp4", probe_tool="stub")

    monkeypatch.setattr(task_runner, "download_media", fake_download)
    monkeypatch.setattr(task_runner, "probe_media", fake_probe)


def _poll_handler(state: dict[str, int], running_first: int) -> object:
    """轮询处理器：前 running_first 次 running，之后 succeeded。"""

    def handler(request: httpx.Request) -> httpx.Response:
        state["polls"] = state.get("polls", 0) + 1
        if state["polls"] <= running_first:
            return httpx.Response(200, json={"status": "running"})
        return httpx.Response(
            200, json={"status": "succeeded", "content": {"video_url": "https://p9.byteimg.com/v.mp4"}}
        )

    return handler


# ---------- 1. 轮询阶梯与轮询次数 ----------


async def test_resumed_video_skips_resubmit_and_keeps_ladder(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """续跑已有任务号的任务：不再提交（不重复计费），且阶梯按真实已等待时长续档。"""
    task_id = await _seed_task(
        session_factory,
        status="submitting",
        remote_task_id="cgt-7",
        poll_attempts=10,
        created_at=_iso_ago(240),
    )
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(task_runner.asyncio, "sleep", fake_sleep)
    _patch_transport(monkeypatch, _poll_handler({}, running_first=1))
    _patch_download(monkeypatch)

    await run_task(task_id)

    task = await _reload(session_factory, task_id)
    assert task.status == "completed"
    assert task.poll_attempts == 12  # 从落库的 10 接着数（两轮），不是从 0 重来
    assert sleeps == [15.0]  # 已等 4 分钟，第 11 次轮询直接进 15 秒档


async def test_fresh_video_starts_from_first_ladder_step(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新任务（无远端凭据）仍从第一档 5 秒开始，不能被"续跑"逻辑带偏。"""
    task_id = await _seed_task(session_factory, status="processing")
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(task_runner.asyncio, "sleep", fake_sleep)

    state = {"polls": 0, "submitted": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            state["submitted"] += 1
            return httpx.Response(200, json={"id": "cgt-9"})
        return _poll_handler(state, running_first=1)(request)  # type: ignore[operator]

    _patch_transport(monkeypatch, handler)
    _patch_download(monkeypatch)

    await run_task(task_id)

    task = await _reload(session_factory, task_id)
    assert state["submitted"] == 1
    assert task.poll_attempts == 2
    assert sleeps == [5.0]


# ---------- 2. 启动恢复的三条分岔 ----------


class _StubQueue:
    """替身队列：只记录被重新入队的任务，不真起 worker。"""

    def __init__(self) -> None:
        self.closed = False
        self.queued: list[int] = []

    async def submit(self, task: SysTask) -> str:
        self.queued.append(task.id)
        return "stub"


@pytest.fixture
def stub_queue(monkeypatch: pytest.MonkeyPatch) -> _StubQueue:
    queue = _StubQueue()
    monkeypatch.setattr(task_runner, "task_queue", queue)
    monkeypatch.setattr(settings, "TASK_QUEUE_ENABLED", True)
    return queue


async def test_resume_requeues_fresh_active_tasks(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    stub_queue: _StubQueue,
) -> None:
    """在时限内的未完成任务重新入队，并回到排队阶段。"""
    task_id = await _seed_task(session_factory, status="submitting", remote_task_id="cgt-1")
    count = await resume_interrupted()

    assert count == 1
    assert stub_queue.queued == [task_id]
    task = await _reload(session_factory, task_id)
    assert task.stage == "queued"
    assert task.status == "submitting"  # 状态由 worker 认领时才推进


async def test_resume_marks_submit_unknown(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    stub_queue: _StubQueue,
) -> None:
    """提交状态未知的任务不入队，转人工核对（防重复计费）。"""
    task_id = await _seed_task(session_factory, status="submitting")
    await resume_interrupted()

    task = await _reload(session_factory, task_id)
    assert stub_queue.queued == []
    assert task.status == "failed"
    assert task.error_code == "SUBMIT_UNKNOWN"
    assert "核对" in (task.error_msg or "")


async def test_resume_rejects_tasks_beyond_max_age(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    stub_queue: _StubQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """超龄任务直接置 TASK_EXPIRED，不去轮询一个早就没了的供应商任务。"""
    monkeypatch.setattr(settings, "TASK_RECOVER_MAX_AGE_HOURS", 2)
    task_id = await _seed_task(
        session_factory,
        status="submitting",
        remote_task_id="cgt-old",
        created_at=_iso_ago(3 * 3600),
    )
    await resume_interrupted()

    task = await _reload(session_factory, task_id)
    assert stub_queue.queued == []
    assert task.status == "failed"
    assert task.error_code == "TASK_EXPIRED"


async def test_resume_skips_when_queue_disabled(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    stub_queue: _StubQueue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """队列关掉时不能假装恢复了任务，否则任务永远停在"排队中"。"""
    monkeypatch.setattr(settings, "TASK_QUEUE_ENABLED", False)
    await _seed_task(session_factory, status="processing")
    assert await resume_interrupted() == 0
    assert stub_queue.queued == []


async def test_resume_skips_when_queue_closed(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    stub_queue: _StubQueue,
) -> None:
    """关闭中的队列不再接单（否则入队后无人消费）。"""
    stub_queue.closed = True
    await _seed_task(session_factory, status="processing")
    assert await resume_interrupted() == 0
    assert stub_queue.queued == []


# ---------- 3. 限流重试 ----------


def test_should_retry_only_safe_cases() -> None:
    """429 可重试；POST 遇 5xx 不重试；额度用尽的 429 也不重试。"""
    assert should_retry(429, "POST") is True
    assert should_retry(429, "GET") is True
    assert should_retry(503, "GET") is True
    assert should_retry(503, "POST") is False
    assert should_retry(500, "GET") is False
    quota = {"error": {"code": "SetLimitExceeded"}}
    assert should_retry(429, "POST", quota) is False
    assert should_retry(429, "GET", quota) is True  # 轮询只是问状态，重试无成本


def test_retry_delay_is_exponential_and_zero_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """退避按 2 的幂增长；配置为 0 时不等待（测试与本地调试友好）。"""
    monkeypatch.setattr(settings, "PROVIDER_RETRY_BACKOFF_SECONDS", 1.0)
    first, second = retry_delay(0), retry_delay(1)
    assert 1.0 <= first <= 1.5
    assert 2.0 <= second <= 3.0
    monkeypatch.setattr(settings, "PROVIDER_RETRY_BACKOFF_SECONDS", 0.0)
    assert retry_delay(3) == 0.0


async def test_rate_limited_submit_is_retried(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """先 429 再成功：自动重试后任务照常完成，而不是把限流当成失败。"""
    monkeypatch.setattr(settings, "PROVIDER_RETRY_MAX", 1)
    task_id = await _seed_task(session_factory, kind="image", status="processing")
    calls: list[str] = []
    state = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, json={"error": {"code": "RateLimitExceeded"}})
        return httpx.Response(200, json={"data": [{"url": "https://p9.byteimg.com/a.png"}]})

    _patch_transport(monkeypatch, handler, calls)
    _patch_download(monkeypatch)

    await run_task(task_id)

    task = await _reload(session_factory, task_id)
    assert task.status == "completed"
    assert calls == ["POST", "POST"]


async def test_post_gateway_error_is_not_retried(
    recovery_env: Path,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST 拿 503 时不自动重发：请求可能已被受理，重试会重复扣费。"""
    monkeypatch.setattr(settings, "PROVIDER_RETRY_MAX", 2)
    task_id = await _seed_task(session_factory, kind="image", status="processing")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}})

    _patch_transport(monkeypatch, handler, calls)
    _patch_download(monkeypatch)

    await run_task(task_id)

    task = await _reload(session_factory, task_id)
    assert calls == ["POST"]
    assert task.status == "failed"
    assert task.error_code == "PROVIDER_UNAVAILABLE"


# ---------- 4. 通道限速 ----------


async def test_rate_limiter_spaces_submissions() -> None:
    """同一通道相邻两次提交至少间隔 60/rpm 秒，不同通道互不影响。"""
    limiter = ChannelRateLimiter()
    waits = [await limiter.acquire("image:ark:1", 600) for _ in range(3)]
    assert waits[0] == 0.0
    assert waits[1] > 0.0  # 600 rpm → 0.1s，第二次必须等
    assert waits[2] > 0.0
    assert (await limiter.acquire("video:ark:2", 600)) == 0.0


async def test_rate_limiter_disabled_by_zero() -> None:
    """rpm=0 表示不限速，本地开发不该被卡。"""
    limiter = ChannelRateLimiter()
    assert [await limiter.acquire("image:mock:1", 0) for _ in range(5)] == [0.0] * 5


def test_parse_iso_tolerates_dirty_values() -> None:
    """脏时间串不能让恢复流程崩：解析失败返回 None。"""
    assert parse_iso(None) is None
    assert parse_iso("") is None
    assert parse_iso("not-a-date") is None
    naive = parse_iso("2026-01-01T00:00:00")
    assert naive is not None and naive.tzinfo is not None
