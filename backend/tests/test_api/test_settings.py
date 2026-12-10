"""设置页 API 测试：密钥加密/脱敏、Agent 路径遍历防护。"""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select

from app.core.security import decrypt_secret
from app.main import app
from app.models.config import AIServiceConfig


async def _create_config(client: AsyncClient, api_key: str = "sk-super-secret-1234") -> dict:
    resp = await client.post(
        "/api/v1/settings/configs",
        json={
            "service_type": "text",
            "provider": "ark",
            "name": "测试文本配置",
            "base_url": "https://example.com/v3",
            "api_key": api_key,
            "model": "test-model",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


async def test_create_encrypts_api_key(client: AsyncClient) -> None:
    """明文密钥入库后必须是密文，且能解密回原文。"""
    created = await _create_config(client)
    assert created["api_key_tail"] == "1234"

    async with app.state.test_session_factory() as session:
        row = await session.scalar(
            select(AIServiceConfig).where(AIServiceConfig.id == created["id"])
        )
        assert row is not None
        assert row.api_key != "sk-super-secret-1234"
        assert decrypt_secret(row.api_key) == "sk-super-secret-1234"


async def test_list_never_returns_full_key(client: AsyncClient) -> None:
    """列表响应绝不出现完整密钥或密文，只给尾 4 位。"""
    await _create_config(client)
    resp = await client.get("/api/v1/settings/configs")
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert len(body) == 1
    assert body[0]["api_key_tail"] == "1234"
    assert "api_key" not in body[0]
    assert "sk-super-secret-1234" not in resp.text


async def test_update_without_key_keeps_old_secret(client: AsyncClient) -> None:
    """编辑时不传 api_key，应保留原密钥不变。"""
    created = await _create_config(client)
    resp = await client.put(
        f"/api/v1/settings/configs/{created['id']}",
        json={"name": "改名后的配置"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["name"] == "改名后的配置"

    async with app.state.test_session_factory() as session:
        row = await session.scalar(
            select(AIServiceConfig).where(AIServiceConfig.id == created["id"])
        )
        assert row is not None
        assert decrypt_secret(row.api_key) == "sk-super-secret-1234"


async def test_binding_rejects_path_traversal(client: AsyncClient) -> None:
    """agent_bindings 的越界路径必须被拒绝（CWE-22）。"""
    resp = await client.put(
        "/api/v1/settings/bindings/script_rewriter",
        json={
            "prompt_path": "../../etc/passwd",
            "skill_paths": [],
        },
    )
    assert resp.status_code == 422, resp.text


async def test_binding_accepts_valid_path(client: AsyncClient) -> None:
    """合法的 workspace 相对路径应能保存。"""
    resp = await client.put(
        "/api/v1/settings/bindings/script_rewriter",
        json={
            "prompt_path": "prompts/script_rewriter.md",
            "skill_paths": ["skills/script-rewriter/SKILL.md"],
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["skill_paths"] == ["skills/script-rewriter/SKILL.md"]


async def test_invalid_service_type_rejected(client: AsyncClient) -> None:
    """非法的 service_type 应被拒绝。"""
    resp = await client.post(
        "/api/v1/settings/configs",
        json={
            "service_type": "audio",
            "name": "非法配置",
            "base_url": "https://example.com",
            "api_key": "sk-x",
        },
    )
    assert resp.status_code == 422, resp.text


async def test_seed_tables_are_queryable(client: AsyncClient) -> None:
    """seed 脚本写入的预设表能通过 API 查询（若已执行 seed）。"""
    resp = await client.get("/api/v1/settings/providers")
    assert resp.status_code == 200
    assert isinstance(resp.json()["data"], list)
