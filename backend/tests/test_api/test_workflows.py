"""人工闸门工作流端到端离线测试：暂停、审批、打回重做、检查点恢复。"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import encrypt_secret
from app.models.config import AIServiceConfig
from app.models.drama import Drama, Episode
from app.services import episode_workflow
from app.services.llm_client import LLMError


@pytest.fixture
def flaky_workflow_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, object]:
    """隔离 checkpoint，并允许按 Agent 类型注入失败以验证闸门拦截。"""
    monkeypatch.setattr(settings, "CHECKPOINT_PATH", str(tmp_path / "checkpoints.sqlite3"))
    state: dict[str, object] = {"fail_on": None, "calls": []}

    async def fake_run_agent(**kwargs: object) -> str:
        calls = state["calls"]
        assert isinstance(calls, list)
        calls.append(kwargs["agent_type"])
        if state["fail_on"] == kwargs["agent_type"]:
            raise LLMError("模拟模型限流或超时")
        return f"完成:{kwargs['agent_type']}"

    monkeypatch.setattr(episode_workflow, "run_agent", fake_run_agent)
    return state


@pytest.fixture
def workflow_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
) -> list[dict[str, object]]:
    """隔离 checkpoint 文件，并用离线假模型替代真实 run_agent。"""
    del session_factory
    monkeypatch.setattr(settings, "CHECKPOINT_PATH", str(tmp_path / "checkpoints.sqlite3"))
    calls: list[dict[str, object]] = []

    async def fake_run_agent(**kwargs: object) -> str:
        calls.append(dict(kwargs))
        return f"完成:{kwargs['agent_type']}"

    monkeypatch.setattr(episode_workflow, "run_agent", fake_run_agent)
    return calls


async def _seed(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as session:
        session.add(Drama(id=1, title="工作流测试剧"))
        session.add(Episode(id=1, episode_number=1, drama_id=1, title="第1集", content="小说原文"))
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


async def test_workflow_gates_approve_and_reject(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    workflow_env: list[dict[str, object]],
) -> None:
    """启动停在剧本闸门；approve 推进；reject 带意见退回同一阶段；最终完成。"""
    await _seed(session_factory)

    res = await client.post("/api/v1/workflows/episodes/1/start", json={})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["status"] == "awaiting_approval"
    assert data["stage"] == "script"
    assert data["interrupt"]["label"] == "剧本定稿"
    assert data["state"]["results"]["script"] == "完成:script_rewriter"
    assert [c["agent_type"] for c in workflow_env] == ["script_rewriter"]

    # 查询状态同样能看到待审批载荷（检查点持久化）
    state = (await client.get("/api/v1/workflows/episodes/1")).json()["data"]
    assert state["status"] == "awaiting_approval" and state["stage"] == "script"

    # 通过剧本闸门 → 资产阶段 → 停在资产确认
    res = await client.post("/api/v1/workflows/episodes/1/resume", json={"action": "approve"})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["status"] == "awaiting_approval"
    assert data["stage"] == "assets"
    assert data["interrupt"]["label"] == "资产确认"
    assert workflow_env[-1]["agent_type"] == "extractor"

    # 打回资产阶段，修改意见必须进入下一轮指令
    res = await client.post(
        "/api/v1/workflows/episodes/1/resume",
        json={"action": "reject", "feedback": "场景漏了天台，请补上"},
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["status"] == "awaiting_approval" and data["stage"] == "assets"
    assert workflow_env[-1]["agent_type"] == "extractor"
    assert "场景漏了天台" in workflow_env[-1]["user_instruction"]

    # 通过资产闸门 → 分镜阶段 → 停在分镜定稿
    data = (
        await client.post("/api/v1/workflows/episodes/1/resume", json={"action": "approve"})
    ).json()["data"]
    assert data["status"] == "awaiting_approval" and data["stage"] == "storyboard"
    assert data["interrupt"]["label"] == "分镜定稿"
    assert workflow_env[-1]["agent_type"] == "storyboard_breaker"

    # 通过分镜闸门 → 完成
    data = (
        await client.post("/api/v1/workflows/episodes/1/resume", json={"action": "approve"})
    ).json()["data"]
    assert data["status"] == "completed" and data["stage"] == "done"
    assert data["interrupt"] is None
    assert set(data["state"]["results"]) == {"script", "assets", "storyboard"}

    state = (await client.get("/api/v1/workflows/episodes/1")).json()["data"]
    assert state["status"] == "completed"


async def test_workflow_rejects_after_limit(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    workflow_env: list[dict[str, object]],
) -> None:
    """连续打回超过上限时终止，避免无限重跑消耗 token。"""
    await _seed(session_factory)
    await client.post("/api/v1/workflows/episodes/1/start", json={})
    last = None
    for index in range(episode_workflow.MAX_REJECTIONS):
        last = await client.post(
            "/api/v1/workflows/episodes/1/resume",
            json={"action": "reject", "feedback": f"第 {index + 1} 次修改"},
        )
        assert last.status_code == 200, last.text
    over = await client.post(
        "/api/v1/workflows/episodes/1/resume",
        json={"action": "reject", "feedback": "继续改"},
    )
    assert over.status_code == 422
    assert "连续退回超过" in over.text
    # 首次启动 1 次；未超限的 3 次打回各重跑一次；超限那次在闸门直接终止不再重跑
    assert [c["agent_type"] for c in workflow_env].count("script_rewriter") == (
        1 + episode_workflow.MAX_REJECTIONS
    )


async def test_resume_without_workflow_returns_404(client: AsyncClient) -> None:
    """未启动过工作流时不能审批。"""
    res = await client.post("/api/v1/workflows/episodes/999/resume", json={"action": "approve"})
    assert res.status_code == 404


async def test_workflow_start_failure_is_reported_and_retryable(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    flaky_workflow_env: dict[str, object],
) -> None:
    """首阶段失败：接口报错、状态显示 failed 而不是 completed，可重试恢复。"""
    await _seed(session_factory)
    flaky_workflow_env["fail_on"] = "script_rewriter"

    res = await client.post("/api/v1/workflows/episodes/1/start", json={})
    assert res.status_code == 422
    assert "模拟模型限流或超时" in res.text

    state = (await client.get("/api/v1/workflows/episodes/1")).json()["data"]
    assert state["status"] == "failed"
    assert state["stage"] == "script"
    assert state["interrupt"] is None
    assert "模拟模型限流或超时" in state["error"]

    flaky_workflow_env["fail_on"] = None
    retried = (await client.post("/api/v1/workflows/episodes/1/retry")).json()["data"]
    assert retried["status"] == "awaiting_approval"
    assert retried["stage"] == "script"
    assert retried["interrupt"]["label"] == "剧本定稿"


async def test_workflow_stage_failure_blocked_before_next_gate(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    flaky_workflow_env: dict[str, object],
) -> None:
    """通过闸门后下一阶段失败：不推进、不显示完成，停在该阶段并可重试。"""
    await _seed(session_factory)
    start = (await client.post("/api/v1/workflows/episodes/1/start", json={})).json()["data"]
    assert start["status"] == "awaiting_approval" and start["stage"] == "script"

    flaky_workflow_env["fail_on"] = "extractor"
    failed = await client.post("/api/v1/workflows/episodes/1/resume", json={"action": "approve"})
    assert failed.status_code == 422
    assert "模拟模型限流或超时" in failed.text

    state = (await client.get("/api/v1/workflows/episodes/1")).json()["data"]
    assert state["status"] == "failed"
    assert state["stage"] == "assets"
    assert state["interrupt"] is None
    assert state["error"] == "模拟模型限流或超时"

    # 失败后不能凭空跳到下一个闸门；重试仍会重新执行资产阶段
    flaky_workflow_env["fail_on"] = None
    retried = (await client.post("/api/v1/workflows/episodes/1/retry")).json()["data"]
    assert retried["status"] == "awaiting_approval"
    assert retried["stage"] == "assets"
    assert retried["interrupt"]["label"] == "资产确认"
    calls = flaky_workflow_env["calls"]
    assert isinstance(calls, list)
    assert calls.count("extractor") == 2

    # 未失败时重试应被拒绝
    noop = await client.post("/api/v1/workflows/episodes/1/retry")
    assert noop.status_code == 422
    assert "没有失败的阶段" in noop.text
