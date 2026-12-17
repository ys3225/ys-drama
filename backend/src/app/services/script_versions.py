"""剧本的版本保存与恢复，手动保存、AI 改写和恢复共用一个写入口。"""

from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.drama import Episode, EpisodeSnapshot
from app.repositories.drama import EpisodeSnapshotRepository


class ScriptConflictError(RuntimeError):
    """改写期间正文或原文有其他变动，禁止覆盖。"""


async def save_script_version(
    session: AsyncSession, episode: Episode, content: str | None
) -> None:
    """原子替换正文，并在同一事务内将被替换的非空正文保存为可恢复版本。"""
    previous = episode.script_content
    if previous == content:
        return
    # 模型回复可能耗时数分钟。仅当阅读时的原文和剧本都没有变化时才写入。
    changed = await session.scalar(
        update(Episode)
        .where(
            Episode.id == episode.id,
            Episode.deleted_at.is_(None),
            Episode.content == episode.content,
            Episode.script_content == previous,
        )
        .values(script_content=content)
        .returning(Episode.id)
    )
    if changed is None:
        raise ScriptConflictError("原文或剧本已变更，请刷新本集后重试")
    if previous:
        await EpisodeSnapshotRepository(session).add(
            EpisodeSnapshot(
                drama_id=episode.drama_id,
                episode_id=episode.id,
                snapshot_type="script",
                label=" ".join(previous.split())[:60],
                payload=previous,
            )
        )
    # SQLite 的 onupdate 时间戳需要显式刷新，避免异步路由序列化时触发隐式 IO。
    await session.refresh(episode)


async def get_script_version(
    session: AsyncSession, episode: Episode, version_id: int
) -> EpisodeSnapshot | None:
    """只读取属于本集的剧本版本，排除分镜等其他快照。"""
    row = await EpisodeSnapshotRepository(session).get(version_id)
    if (
        row is None
        or row.snapshot_type != "script"
        or row.episode_id != episode.id
        or row.drama_id != episode.drama_id
    ):
        return None
    return row
