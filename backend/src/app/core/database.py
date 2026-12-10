"""数据库基础设施：SQLAlchemy 2.0 async + aiosqlite + WAL。

设计意图：
    - WAL 模式降低读写互相阻塞，busy_timeout 降低并发写冲突
    - Base 由所有 ORM 模型继承，create_all 幂等，首次启动自动建表
    - get_db 作为 FastAPI 依赖，异常时回滚、正常时提交，session 永远关闭
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.core.paths import ensure_runtime_dirs
from app.models.base import Base

ensure_runtime_dirs()

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
)


@event.listens_for(engine.sync_engine, "connect")
def _configure_sqlite(dbapi_connection: Any, connection_record: Any) -> None:  # noqa: ANN401
    """每次建立 SQLite 连接时设置 PRAGMA（FK 默认关闭，必须显式打开）。"""
    del connection_record  # 未使用，显式释放避免 lint 噪音
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def init_db() -> None:
    """幂等建表 + 补列；模型 import 在此完成，避免循环引用。"""
    from app import models  # noqa: F401
    from app.core.schema_patch import apply_column_patches

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await apply_column_patches(conn)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每个请求一个 session，异常回滚。"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
