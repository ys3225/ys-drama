"""资产图片导入：角色 / 场景 / 道具定妆照上传、按名称入库与分集/分镜绑定。

约定：
    - 图片按内容寻址存到 `generated/image/import/<sha16>.<ext>`，同内容同剧不重复落盘/登记；
    - 角色/场景/道具按归一化名称在剧内去重：同名复用已有记录，只更新图片并保留旧图；
    - 自动关联到导入目标分集（episode_characters / episode_scenes / episode_props），
      并可按名称命中分镜（同一张图仍留在素材库）；
    - 不自动触发任何生成/拆解，动作完成后由用户自行继续。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.agent_tools import normalize_location, normalize_name
from app.core.paths import storage_root
from app.core.response import now
from app.models.asset import (
    Character,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.drama import Episode
from app.models.import_job import AssetMount, ImportBatch
from app.models.task import Asset
from app.services import video_import as vi
from app.services.media_probe import MediaInfo, probe_media
from app.services.media_store import public_url

MAX_IMAGE_BYTES = 20 * 1024 * 1024
ASSET_KINDS = {"character", "scene", "prop"}
MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _safe_label(value: str | None, limit: int) -> str:
    return (value or "").strip()[:limit]


def _looks_like_image(head: bytes, extension: str) -> bool:
    """按文件头确认扩展名与真实格式一致，避免把可执行文件改名成图片上传。"""
    if extension in {".jpg", ".jpeg"}:
        return head.startswith(b"\xff\xd8\xff")
    if extension == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == ".webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


def _parse_numbers(raw: str | None) -> list[int] | None:
    """解析显式镜号列表；未提供返回 None（走自动匹配），提供但为空返回 []。"""
    if raw is None:
        return None
    parts = [part for part in re.split(r"[,，、;；\s]+", raw.strip()) if part]
    numbers: list[int] = []
    for part in parts:
        match = re.fullmatch(r"0*(\d+)", part)
        if match:
            value = int(match.group(1))
            if value > 0 and value not in numbers:
                numbers.append(value)
    return numbers


async def _ensure_image_asset(
    session: AsyncSession,
    batch: ImportBatch,
    filename: str,
    extension: str,
    size: int,
    checksum: str,
    info: MediaInfo,
    name: str,
    description: str | None,
    temp: Path,
    relative: str,
) -> tuple[Asset, bool]:
    """登记图片素材：同剧同内容复用已有 Asset，否则新建；文件内容寻址不重复存盘。"""
    destination = storage_root() / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        temp.unlink(missing_ok=True)
    else:
        os.replace(temp, destination)

    existing = await session.scalar(
        select(Asset)
        .where(
            Asset.drama_id == batch.drama_id,
            Asset.type == "image",
            Asset.checksum_sha256 == checksum,
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.id)
    )
    if existing is not None:
        return existing, False

    asset = Asset(
        drama_id=batch.drama_id,
        episode_id=batch.episode_id,
        name=name,
        description=(description or f"外部导入图片：{filename}")[:200],
        type="image",
        category="imported",
        url=public_url(relative),
        local_path=relative,
        file_size=size,
        mime_type=MIME_BY_EXT.get(extension, "image/jpeg"),
        width=info.width,
        height=info.height,
        format=info.format,
        checksum_sha256=checksum,
        version=1,
        imported_at=now(),
        details={
            "source": "import",
            "original_filename": filename,
            "source_platform": batch.source_platform or "manual_upload",
            "checksum_sha256": checksum,
            "imported_at": now(),
            "probe": {
                "width": info.width,
                "height": info.height,
                "format": info.format,
                "tool": info.probe_tool,
            },
        },
    )
    session.add(asset)
    await session.flush()
    return asset, True


def _matches_text(board: Storyboard, name: str) -> bool:
    """分镜正文/提示词/标题里出现该名称（子串）即视为关联候选。"""
    needle = name.strip()
    if not needle:
        return False
    haystack = "\n".join(
        filter(
            None,
            (
                board.title,
                board.description,
                board.video_prompt,
                board.image_prompt,
                board.location,
            ),
        )
    )
    return needle in haystack


async def _resolve_target_boards(
    session: AsyncSession,
    episode_id: int,
    numbers: list[int] | None,
    auto_match: object,
    scene: Scene | None = None,
    entity_name: str = "",
    entity: Character | Prop | None = None,
) -> tuple[list[Storyboard], list[int]]:
    """挑出要绑定的分镜：显式镜号优先，否则按名称/场景自动匹配。返回 (分镜, 缺失镜号)。"""
    boards = list(
        await session.scalars(
            select(Storyboard)
            .where(Storyboard.episode_id == episode_id, Storyboard.deleted_at.is_(None))
            .order_by(Storyboard.storyboard_number)
        )
    )
    if numbers is not None:
        by_number = {b.storyboard_number: b for b in boards}
        selected = [by_number[n] for n in numbers if n in by_number]
        missing = [n for n in numbers if n not in by_number]
        return selected, missing

    if not auto_match:
        return [], []

    matched: list[Storyboard] = []
    for board in boards:
        if scene is not None:
            if board.scene_id == scene.id or (
                board.location
                and normalize_location(board.location) == normalize_location(scene.location)
            ):
                matched.append(board)
        elif entity is not None and _matches_text(board, entity_name):
            matched.append(board)
    return matched, []


async def _link_episode(session: AsyncSession, model: type, episode_id: int, column: str, entity_id: int) -> bool:
    """写入分集-资产关联（已存在则跳过），返回是否新建。"""
    exists = await session.scalar(
        select(model.id).where(
            getattr(model, "episode_id") == episode_id,
            getattr(model, column) == entity_id,
        )
    )
    if exists is not None:
        return False
    session.add(model(episode_id=episode_id, **{column: entity_id}))
    await session.flush()
    return True


async def _bind_board_entities(
    session: AsyncSession,
    boards: list[Storyboard],
    kind: str,
    entity_id: int,
    scene: Scene | None = None,
) -> list[int]:
    """把角色/道具/场景写到分镜关联；返回本次新绑定的镜号。"""
    newly: list[int] = []
    for board in boards:
        if kind == "character":
            exists = await session.scalar(
                select(StoryboardCharacter.character_id).where(
                    StoryboardCharacter.storyboard_id == board.id,
                    StoryboardCharacter.character_id == entity_id,
                )
            )
            if exists is None:
                session.add(
                    StoryboardCharacter(storyboard_id=board.id, character_id=entity_id)
                )
                newly.append(board.storyboard_number)
        elif kind == "prop":
            exists = await session.scalar(
                select(StoryboardProp.prop_id).where(
                    StoryboardProp.storyboard_id == board.id,
                    StoryboardProp.prop_id == entity_id,
                )
            )
            if exists is None:
                session.add(StoryboardProp(storyboard_id=board.id, prop_id=entity_id))
                newly.append(board.storyboard_number)
        elif kind == "scene" and scene is not None and board.scene_id != scene.id:
            board.scene_id = scene.id
            newly.append(board.storyboard_number)
    await session.flush()
    return newly


async def ingest_asset(
    session: AsyncSession,
    batch: ImportBatch,
    upload: UploadFile,
    filename: str,
    kind: str,
    *,
    name: str | None = None,
    description: str | None = None,
    auto_bind: bool = True,
    storyboard_numbers: str | None = None,
    scene_time: str | None = None,
) -> dict[str, object]:
    """导入单张角色/场景/道具图片并完成去重、入库、分集与分镜绑定。"""
    if kind not in ASSET_KINDS:
        raise vi.ImportFailure(422, "资产类型仅支持 character / scene / prop")
    extension = Path(filename).suffix.lower()
    if extension not in MIME_BY_EXT:
        raise vi.ImportFailure(415, "资产图片仅支持 jpg / jpeg / png / webp")

    episode = await session.scalar(
        select(Episode)
        .where(Episode.id == batch.episode_id, Episode.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if episode is None:
        raise vi.ImportFailure(404, "目标分集不存在或已删除")

    label = _safe_label(name, 100) or Path(filename).stem.strip()[:100] or "未命名"
    desc = _safe_label(description, 2000) or None
    temp_dir = storage_root() / "generated" / "image" / "import" / "_tmp"
    temp = temp_dir / f"{os.getpid()}-{vi.now().replace(':', '').replace('+', '')}-{abs(hash(filename)) % 999983}.part"
    try:
        size, checksum = await vi._spool(upload, temp, MAX_IMAGE_BYTES, "图片")
        with temp.open("rb") as stream:
            head = stream.read(16)
        if not _looks_like_image(head, extension):
            raise vi.ImportFailure(415, "文件内容不是有效的图片（扩展名或文件头不匹配）")
        info = await probe_media(temp)
        if not info.width or not info.height:
            raise vi.ImportFailure(415, "无法识别图片宽高，可能文件已损坏")

        relative = f"generated/image/import/{checksum[:16]}{extension}"
        asset, asset_created = await _ensure_image_asset(
            session, batch, filename, extension, size, checksum, info,
            label, desc, temp, relative,
        )
    finally:
        temp.unlink(missing_ok=True)

    numbers = _parse_numbers(storyboard_numbers)
    drama_id = batch.drama_id
    image_changed = False
    created = False
    previous_image: str | None = None
    entity_id: int
    bound_boards: list[Storyboard] = []
    missing_numbers: list[int] = []
    episode_linked = False

    if kind == "character":
        key = normalize_name(label)
        candidates = list(
            await session.scalars(
                select(Character).where(
                    Character.drama_id == drama_id, Character.deleted_at.is_(None)
                )
            )
        )
        entity = next((c for c in candidates if normalize_name(c.name) == key), None)
        if entity is None:
            entity = Character(
                drama_id=drama_id,
                name=label,
                description=desc,
                appearance=desc,
                image_url=asset.url,
                local_path=relative,
                sort_order=len(candidates),
            )
            session.add(entity)
            await session.flush()
            created = True
            image_changed = True
        else:
            previous_image = entity.image_url
            if entity.image_url != asset.url:
                entity.image_url = asset.url
                entity.local_path = relative
                image_changed = True
            if desc and not entity.description:
                entity.description = desc
        episode_linked = await _link_episode(
            session, EpisodeCharacter, episode.id, "character_id", entity.id
        )
        bound_boards, missing_numbers = await _resolve_target_boards(
            session, episode.id, numbers, auto_bind, entity_name=entity.name, entity=entity
        )
        newly = await _bind_board_entities(session, bound_boards, "character", entity.id)
        entity_id = entity.id
    elif kind == "prop":
        key = normalize_name(label)
        candidates = list(
            await session.scalars(
                select(Prop).where(Prop.drama_id == drama_id, Prop.deleted_at.is_(None))
            )
        )
        entity = next((p for p in candidates if normalize_name(p.name) == key), None)
        if entity is None:
            entity = Prop(
                drama_id=drama_id,
                name=label,
                description=desc,
                prompt=desc,
                image_url=asset.url,
                local_path=relative,
            )
            session.add(entity)
            await session.flush()
            created = True
            image_changed = True
        else:
            previous_image = entity.image_url
            if entity.image_url != asset.url:
                entity.image_url = asset.url
                entity.local_path = relative
                image_changed = True
            if desc and not entity.description:
                entity.description = desc
        episode_linked = await _link_episode(
            session, EpisodeProp, episode.id, "prop_id", entity.id
        )
        bound_boards, missing_numbers = await _resolve_target_boards(
            session, episode.id, numbers, auto_bind, entity_name=entity.name, entity=entity
        )
        newly = await _bind_board_entities(session, bound_boards, "prop", entity.id)
        entity_id = entity.id
    else:  # scene
        key_loc = normalize_location(label)
        candidates = list(
            await session.scalars(
                select(Scene).where(Scene.drama_id == drama_id, Scene.deleted_at.is_(None))
            )
        )
        entity = next(
            (s for s in candidates if normalize_location(s.location) == key_loc and s.episode_id == episode.id),
            None,
        ) or next((s for s in candidates if normalize_location(s.location) == key_loc), None)
        if entity is None:
            entity = Scene(
                drama_id=drama_id,
                episode_id=episode.id,
                location=label,
                time=_safe_label(scene_time, 50) or "白天",
                prompt=desc or label,
                image_url=asset.url,
                local_path=relative,
                status="ready",
            )
            session.add(entity)
            await session.flush()
            created = True
            image_changed = True
        else:
            previous_image = entity.image_url
            if entity.image_url != asset.url:
                entity.image_url = asset.url
                entity.local_path = relative
                image_changed = True
            if desc and not entity.prompt:
                entity.prompt = desc
            if desc and not entity.lighting:
                entity.lighting = None
        episode_linked = await _link_episode(
            session, EpisodeScene, episode.id, "scene_id", entity.id
        )
        bound_boards, missing_numbers = await _resolve_target_boards(
            session, episode.id, numbers, auto_bind, scene=entity
        )
        newly = await _bind_board_entities(session, bound_boards, "scene", entity.id, scene=entity)
        entity_id = entity.id

    if image_changed and not created:
        session.add(
            AssetMount(
                asset_id=asset.id,
                drama_id=drama_id,
                episode_id=episode.id,
                mount_role=f"{kind}_image",
                previous_url=previous_image,
                import_batch_id=batch.id,
            )
        )
        await session.flush()

    if created:
        action = "created"
    elif image_changed:
        action = "updated_existing"
    else:
        action = "already_mounted"

    bound_numbers = [b.storyboard_number for b in bound_boards]
    result: dict[str, object] = {
        "action": action,
        "entity_type": kind,
        "entity_id": entity_id,
        "name": label,
        "created": created,
        "image_changed": image_changed,
        "asset_id": asset.id,
        "asset_created": asset_created,
        "image_url": asset.url,
        "previous_image_url": previous_image,
        "width": info.width,
        "height": info.height,
        "episode_linked": episode_linked,
        "bound_storyboards": bound_numbers,
        "newly_bound_storyboards": newly,
        "missing_storyboard_numbers": missing_numbers,
        "auto_bind": numbers is None and bool(auto_bind),
        "video_stale": False,
    }
    return await vi._record_success(
        session,
        batch,
        kind=kind,
        filename=filename,
        action=action,
        asset_id=asset.id,
        storyboard_id=bound_boards[0].id if bound_boards else None,
        result=result,
    )
