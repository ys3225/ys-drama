"""资产查询 API：按剧集列出角色/场景/道具，供工作台资产面板展示。"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from app.agents.tools.agent_tools import AgentTools, normalize_name
from app.core.ffmpeg import FfmpegMissingError, run_ffmpeg_async
from app.core.paths import storage_root
from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import Character, Prop, Scene, Storyboard
from app.models.drama import Drama, Episode
from app.models.task import Asset
from app.services.compose import local_file_for_url

router = APIRouter(prefix="/assets", tags=["assets"])


class PropCreate(BaseModel):
    episode_id: int
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=2000)


@router.post("/props", status_code=201)
async def add_prop(session: SessionDep, payload: PropCreate) -> dict[str, object]:
    """人工补充遗漏的道具。复用提取流程的归一化规则，不覆盖已有道具。"""
    await session.execute(text("BEGIN IMMEDIATE"))
    episode = await session.scalar(select(Episode).join(Drama, Drama.id == Episode.drama_id).where(
        Episode.id == payload.episode_id, Episode.deleted_at.is_(None), Drama.deleted_at.is_(None)
    ))
    if not episode:
        raise HTTPException(404, "分集不存在")
    name = normalize_name(payload.name.strip())
    if not name or not payload.description.strip():
        raise HTTPException(422, "请填写道具名称和外观")
    names = await session.scalars(select(Prop.name).where(
        Prop.drama_id == episode.drama_id, Prop.deleted_at.is_(None)
    ))
    if any(normalize_name(existing) == name for existing in names):
        raise HTTPException(409, "剧中已有同名道具，请直接在分镜中绑定")
    tools = AgentTools(session, episode.id, episode.drama_id)
    await tools.save_dedup_props({"props": [payload.model_dump()]})
    return ok({"name": name})


class CaptureFrame(BaseModel):
    storyboard_id: int
    video_url: str
    seconds: float = Field(ge=0, le=3600, allow_inf_nan=False)


@router.post("/frames", status_code=201)
async def capture_frame(payload: CaptureFrame, session: SessionDep) -> dict[str, object]:
    """从本剧已生成视频取一帧供后续选用，不改动任何分镜。"""
    row = (await session.execute(
        select(Storyboard, Episode.drama_id)
        .join(Episode, Episode.id == Storyboard.episode_id)
        .join(Drama, Drama.id == Episode.drama_id)
        .where(Storyboard.id == payload.storyboard_id, Storyboard.deleted_at.is_(None),
               Episode.deleted_at.is_(None), Drama.deleted_at.is_(None))
    )).first()
    if not row:
        raise HTTPException(404, "分镜不存在")
    board, drama_id = row
    if board.video_url != payload.video_url:
        raise HTTPException(409, "视频已变更，请刷新后重新选帧")
    source = local_file_for_url(board.video_url)
    if not source:
        raise HTTPException(422, "未找到本地视频")
    relative = f"generated/frames/{uuid4().hex}.jpg"
    dest = storage_root() / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = await run_ffmpeg_async([
            "-ss", f"{payload.seconds:.6f}", "-i", str(source),
            "-frames:v", "1", "-q:v", "2", str(dest),
        ], timeout=30)
        if not result.ok or not dest.exists() or not dest.stat().st_size:
            raise HTTPException(422, "无法截取该帧，请稍向前移动播放位置")
        asset = Asset(
            drama_id=drama_id, episode_id=board.episode_id, storyboard_id=board.id,
            type="image", name=f"镜头 {board.storyboard_number} · {payload.seconds:.2f}s",
            local_path=relative, url=f"/static/{relative}", mime_type="image/jpeg",
            file_size=dest.stat().st_size, details={"source": board.video_url,
                                                   "seconds": payload.seconds},
        )
        session.add(asset)
        await session.flush()
        response = ok({"id": asset.id, "name": asset.name, "url": asset.url})
        await session.commit()
        return response
    except FfmpegMissingError as exc:
        raise HTTPException(503, "未安装 FFmpeg，无法截帧") from exc
    except Exception:
        dest.unlink(missing_ok=True)
        raise


@router.get("/images")
async def image_choices(session: SessionDep, drama_id: int) -> dict[str, object]:
    """只列出本剧集可用的本地参考图。"""
    images = await session.scalars(
        select(Asset)
        .where(
            Asset.drama_id == drama_id,
            Asset.type == "image",
            Asset.deleted_at.is_(None),
            Asset.local_path.is_not(None),
        )
        .order_by(Asset.id.desc())
    )
    return ok([
        {"id": row.id, "name": row.name or f"#{row.id}", "url": f"/static/{row.local_path}"}
        for row in images
    ])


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
