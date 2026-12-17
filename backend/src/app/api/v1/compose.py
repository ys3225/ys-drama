"""成片合成 API，保留同步接口，工作台走后台任务并轮询最新版本。"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.core.response import ok
from app.dependencies import SessionDep
from app.models.asset import Storyboard
from app.models.drama import Episode
from app.models.task import Asset, VideoMerge
from app.schemas.edit_plan import EditPlan
from app.services.compose import (
    extract_spoken,
    local_file_for_url,
    reserve_composition,
    run_composition,
)

router = APIRouter(prefix="/compose", tags=["compose"])


class ComposeIn(BaseModel):
    """兼容旧版客户端，输出版本始终由服务端分配。"""

    edit_plan: EditPlan | None = None
    attempt: int = Field(default=0, ge=0)
    voiceover: bool = Field(default=False, description="按字幕生成中文配音并混入成片")


async def _episode(session: SessionDep, episode_id: int) -> Episode:
    """校验分集存在且未删除。"""
    episode = await session.get(Episode, episode_id)
    if episode is None or episode.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    return episode


@router.post("/episodes/{episode_id}")
async def compose(
    session: SessionDep, episode_id: int, payload: ComposeIn | None = None
) -> dict[str, object]:
    """兼容旧同步调用，正在合成同一集时拒绝重复请求。"""
    episode = await _episode(session, episode_id)
    job, created = await reserve_composition(session, episode)
    if not created:
        raise HTTPException(status_code=409, detail="该集已有合成任务")
    result = await run_composition(
        async_sessionmaker(bind=session.bind, expire_on_commit=False),
        job.id,
        voiceover=bool(payload and payload.voiceover),
        edit_plan=payload.edit_plan if payload else None,
    )
    if result is None:
        await session.refresh(job)
        raise HTTPException(status_code=422, detail=job.error_msg or "合成失败")
    return ok(
        {
            "url": result.url,
            "relative": result.relative,
            "duration": result.duration,
            "width": result.width,
            "height": result.height,
            "segments": result.segments,
            "cues": result.cues,
            "missing_storyboards": result.missing,
            "mock_storyboards": result.mock_storyboards,
            "voices": result.voices,
            "silent_shots": result.silent_shots,
            "short_shots": result.short_shots,
            "dissolves": result.dissolves,
            "preview": result.preview,
            "blockers": result.blockers,
        }
    )


@router.post("/episodes/{episode_id}/jobs", status_code=status.HTTP_202_ACCEPTED)
async def submit_composition(
    session: SessionDep,
    episode_id: int,
    background: BackgroundTasks,
    edit_plan: EditPlan | None = None,
    voiceover: bool = False,
) -> dict[str, object]:
    """提交后台合成，同集正在处理时返回相同任务号。"""
    episode = await _episode(session, episode_id)
    job, created = await reserve_composition(session, episode)
    if created:
        factory = async_sessionmaker(bind=session.bind, expire_on_commit=False)
        background.add_task(
            run_composition, factory, job.id, voiceover=voiceover, edit_plan=edit_plan
        )
    return ok({"id": job.id, "status": job.status})


@router.get("/episodes/{episode_id}/edit-options")
async def edit_options(session: SessionDep, episode_id: int) -> dict[str, object]:
    """列出本集角色及可用作插镜的同分镜历史素材。"""
    episode = await _episode(session, episode_id)
    boards = list(
        await session.scalars(
            select(Storyboard).where(
                Storyboard.episode_id == episode.id, Storyboard.deleted_at.is_(None)
            )
        )
    )
    current = {b.id: b.video_url for b in boards}
    speakers = sorted(
        {line.speaker for board in boards for line in extract_spoken(board.description or "")}
    )
    takes = await session.scalars(
        select(Asset)
        .where(
            Asset.storyboard_id.in_(current.keys()),
            Asset.drama_id == episode.drama_id,
            Asset.type == "video",
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.id.desc())
    )
    return ok(
        {
            "fps": settings.COMPOSE_FPS,
            "speakers": speakers,
            "takes": [
                {"id": a.id, "shot": a.storyboard_id, "url": a.url}
                for a in takes
                if a.episode_id in (None, episode_id)
                and a.url != current.get(a.storyboard_id)
                and (a.details or {}).get("provider") != "mock"
                and not (a.details or {}).get("placeholder")
                and local_file_for_url(a.url)
            ],
        }
    )


def _version(asset: Asset) -> dict[str, object]:
    """返回可播放版本的展示字段，同时兼容旧成片资产。"""
    details = asset.details or {}
    return {
        "url": asset.url,
        "relative": asset.local_path or "",
        "duration": details.get("duration", asset.duration or 0),
        "width": asset.width,
        "height": asset.height,
        "segments": details.get("segments", 0),
        "cues": details.get("cues", 0),
        "missing_storyboards": details.get("missing_storyboards", []),
        "mock_storyboards": details.get("mock_storyboards", []),
        "voices": details.get("voices", 0),
        "edit_plan": details.get("edit_plan"),
        "voiceover": details.get("voiceover", False),
        "silent_shots": details.get("silent_shots", []),
        "short_shots": details.get("short_shots", []),
        "dissolves": details.get("dissolves", 0),
        "blockers": details.get("blockers", []),
        "preview": asset.category == "compose_preview",
        "created_at": asset.created_at,
        "asset_id": asset.id,
    }


@router.get("/episodes/{episode_id}/jobs/latest")
async def latest_composition(session: SessionDep, episode_id: int) -> dict[str, object]:
    """取最新任务状态及最近 30 个成功导出的版本。"""
    episode = await _episode(session, episode_id)
    job = await session.scalar(
        select(VideoMerge)
        .where(
            VideoMerge.episode_id == episode.id,
            VideoMerge.provider == "ffmpeg",
            VideoMerge.deleted_at.is_(None),
        )
        .order_by(VideoMerge.id.desc())
        .limit(1)
    )
    assets = await session.scalars(
        select(Asset)
        .where(
            Asset.episode_id == episode.id,
            Asset.category.in_(("compose", "compose_preview")),
            Asset.url.is_not(None),
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.id.desc())
        .limit(30)
    )
    # 老版本会重复使用同一个输出路径，仅保留该路径最后一次生成的元信息。
    history: dict[str, dict[str, object]] = {}
    for asset in assets:
        if asset.url and asset.url not in history:
            history[asset.url] = _version(asset)
    return ok(
        {
            "id": job.id if job else None,
            "status": job.status if job else None,
            "error_msg": job.error_msg if job else None,
            "result": next(iter(history.values()), None),
            "history": list(history.values()),
            "published_url": episode.video_url,
        }
    )
