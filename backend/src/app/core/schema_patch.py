"""轻量 schema 补丁：给已存在的表补列（SQLite 上 create_all 不会改表）。

为什么不引入 Alembic：
    项目早期单机 SQLite、表结构由 ORM 定义，版本化迁移链的收益远小于成本。
    这里只做"加列"这一种最小变更，且完全幂等：先查 pragma，缺了才 ALTER。

用法：
    在 init_db() 里紧随 create_all 之后调用 apply_column_patches()。
    以后新增列，往 COLUMN_PATCHES 里加一行即可（不要改历史项）。
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

COLUMN_PATCHES: tuple[tuple[str, str, str], ...] = (
    # (表名, 列名, 列定义)
    ("assets", "details", "JSON"),
    ("sys_task", "poll_attempts", "INTEGER NOT NULL DEFAULT 0"),
)


async def apply_column_patches(conn: AsyncConnection) -> list[str]:
    """补齐缺失的列，返回实际执行的补丁描述（供启动日志输出）。"""
    applied: list[str] = []
    for table, column, definition in COLUMN_PATCHES:
        existing = await conn.execute(text(f"PRAGMA table_info({table})"))
        columns = {str(row[1]) for row in existing.fetchall()}
        if not columns:
            continue  # 表还不存在，create_all 会带完整定义建出来
        if column in columns:
            continue
        await conn.execute(
            text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        )
        applied.append(f"{table}.{column}")
    return applied
