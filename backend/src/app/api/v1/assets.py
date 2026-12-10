"""资产查询 API：按剧集列出角色/场景/道具，供工作台资产面板展示。"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import Character, Prop, Scene

router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("")
async def list_assets(session: SessionDep, drama_id: int) -> dict[str, object]:
    """列出某剧集的角色/场景/道具（未删除）。"""
    chars = (
        await session.execute(
            select(Character).where(
                Character.drama_id == drama_id, Character.deleted_at.is_(None)
            )
        )
    ).scalars().all()
    scenes = (
        await session.execute(
            select(Scene).where(Scene.drama_id == drama_id, Scene.deleted_at.is_(None))
        )
    ).scalars().all()
    props = (
        await session.execute(
            select(Prop).where(Prop.drama_id == drama_id, Prop.deleted_at.is_(None))
        )
    ).scalars().all()

    return ok(
        {
            "characters": [
                {
                    "id": c.id,
                    "name": c.name,
                    "role": c.role,
                    "appearance": c.appearance,
                    "styling": c.styling,
                    "image_url": c.image_url,
                }
                for c in chars
            ],
            "scenes": [
                {
                    "id": s.id,
                    "location": s.location,
                    "time": s.time,
                    "prompt": s.prompt,
                    "lighting": s.lighting,
                    "image_url": s.image_url,
                }
                for s in scenes
            ],
            "props": [
                {
                    "id": p.id,
                    "name": p.name,
                    "type": p.type,
                    "description": p.description,
                    "image_url": p.image_url,
                }
                for p in props
            ],
        }
    )
