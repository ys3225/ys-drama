"""整集分镜历史。归档冻结旧分镜和关联，恢复时复制成全新的镜头 ID。"""

from __future__ import annotations

import json

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Storyboard, StoryboardCharacter, StoryboardProp
from app.models.base import utcnow
from app.models.drama import Episode, EpisodeSnapshot


async def archive_storyboards(
    session: AsyncSession, episode_id: int, drama_id: int, label: str
) -> None:
    """在覆盖事务中将现有镜头设为只读。保留 URL 和关联供历史恢复。"""
    archived = await session.scalars(
        update(Storyboard)
        .where(Storyboard.episode_id == episode_id, Storyboard.deleted_at.is_(None))
        .values(deleted_at=utcnow())
        .returning(Storyboard.id)
    )
    ids = list(archived)
    if ids:
        session.add(
            EpisodeSnapshot(
                episode_id=episode_id,
                drama_id=drama_id,
                snapshot_type="storyboards",
                label=label,
                payload=json.dumps({"ids": ids}),
            )
        )
        await session.flush()


def archived_ids(version: EpisodeSnapshot) -> list[int]:
    """校验快照索引，损坏或旧格式记录不可用于恢复。"""
    try:
        data = json.loads(version.payload)
    except ValueError:
        return []
    ids = data.get("ids") if isinstance(data, dict) else None
    if not isinstance(ids, list) or not all(type(i) is int for i in ids):
        return []
    return ids


async def restore_storyboards(
    session: AsyncSession, episode: Episode, version: EpisodeSnapshot
) -> int:
    """保留当前版本，复制已归档的分镜、角色造型与道具。返回恢复的条数。"""
    ids = archived_ids(version)
    originals = list(
        await session.scalars(
            select(Storyboard)
            .where(
                Storyboard.id.in_(ids),
                Storyboard.episode_id == episode.id,
                Storyboard.deleted_at.is_not(None),
            )
            .order_by(Storyboard.storyboard_number)
        )
    )
    if not originals or len(originals) != len(ids):
        return 0
    await archive_storyboards(session, episode.id, episode.drama_id, "恢复前自动备份")
    # 生成新 ID，不会让此前仍在途的任务覆盖这次恢复的内容。
    fields = [
        c.key
        for c in Storyboard.__table__.columns
        if c.key not in {"id", "created_at", "updated_at", "deleted_at"}
    ]
    copies = {
        board.id: Storyboard(**{field: getattr(board, field) for field in fields})
        for board in originals
    }
    session.add_all(copies.values())
    await session.flush()
    for model in (StoryboardCharacter, StoryboardProp):
        links = await session.scalars(select(model).where(model.storyboard_id.in_(ids)))
        for link in links:
            attrs = {
                c.key: getattr(link, c.key)
                for c in model.__table__.columns
                if c.key != "storyboard_id"
            }
            session.add(model(storyboard_id=copies[link.storyboard_id].id, **attrs))
    await session.flush()
    return len(copies)
