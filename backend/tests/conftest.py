"""测试共享 fixtures：临时 SQLite + HTTP 客户端。

用临时文件数据库而不是 :memory:，避免 aiosqlite 多连接各自独立的问题。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app import models  # noqa: F401  确保模型已注册到 metadata
from app.config import settings
from app.core.database import get_db
from app.main import app
from app.models.base import Base


@pytest.fixture(autouse=True)
def disable_task_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试期间禁用后台队列。

    否则接口测试创建的 task 会被 worker 取走，而 worker 用的是真实库与真实存储，
    会污染开发数据。要测执行逻辑的用例自己 patch AsyncSessionLocal 后直接调 run_task。
    """
    monkeypatch.setattr(settings, "TASK_QUEUE_ENABLED", False)
    # 即使开发者本地 .env 开了生产登录，测试仍只使用临时库和离线配置。
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "STUDIO_PASSWORD", "")


@pytest.fixture
async def session_factory(tmp_path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """独立的临时库 session 工厂：测试直接操作数据层时用（无需 HTTP 客户端）。"""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    app.state.test_session_factory = factory
    try:
        yield factory
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


@pytest.fixture
async def client(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    """HTTP 客户端，共享 session_factory 的临时库。"""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
