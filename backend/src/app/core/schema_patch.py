"""轻量 schema 补丁：给已存在的表补列（SQLite 上 create_all 不会改表）。

为什么不引入 Alembic：
    项目早期单机 SQLite、表结构由 ORM 定义，版本化迁移链的收益远小于成本。
    负责补列及默认配置唯一性约束，重复执行不改变已处理的数据。

用法：
    在 init_db() 里紧随 create_all 之后调用 apply_column_patches()。
    以后新增列，往 COLUMN_PATCHES 里加一行即可（不要改历史项）。
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

COLUMN_PATCHES: tuple[tuple[str, str, str], ...] = (
    # (表名, 列名, 列定义)
    ("storyboards", "script_scene", "INTEGER"),
    ("assets", "details", "JSON"),
    ("sys_task", "poll_attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("assets", "video_type", "VARCHAR DEFAULT 'internal'"),
    ("assets", "source_platform", "VARCHAR"),
    ("assets", "source_ref", "VARCHAR"),
    ("assets", "checksum_sha256", "VARCHAR"),
    ("assets", "version", "INTEGER DEFAULT 1"),
    ("assets", "imported_at", "VARCHAR"),
    ("episodes", "video_stale", "BOOLEAN NOT NULL DEFAULT 0"),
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
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
        applied.append(f"{table}.{column}")
    # 兼容旧库中重复的默认项，保留原 _pick 选中的一条。
    await conn.execute(
        text("""
        UPDATE ai_service_configs SET is_default = 0 WHERE id IN (
          SELECT id FROM (
            SELECT id, ROW_NUMBER() OVER (
              PARTITION BY service_type ORDER BY COALESCE(priority, 0) DESC, id
            ) AS position FROM ai_service_configs
            WHERE is_default = 1 AND is_active = 1
          ) WHERE position > 1
        )
    """)
    )
    await conn.execute(
        text("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_active_default
        ON ai_service_configs(service_type) WHERE is_default = 1 AND is_active = 1
    """)
    )
    # 旧素材的校验和原本只存在 details JSON 里，回填到独立列供导入去重查询。
    await conn.execute(
        text("""
        UPDATE assets
           SET checksum_sha256 = json_extract(details, '$.checksum_sha256')
         WHERE checksum_sha256 IS NULL
           AND details IS NOT NULL
           AND json_valid(details)
    """)
    )
    await conn.execute(
        text("""
        CREATE INDEX IF NOT EXISTS ix_assets_checksum_sha256 ON assets(checksum_sha256)
    """)
    )
    await conn.execute(
        text("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_source_ref_version
        ON assets(source_platform, source_ref, checksum_sha256)
        WHERE source_ref IS NOT NULL AND checksum_sha256 IS NOT NULL
    """)
    )
    return applied
