"""外部内容导入服务：批次创建、视频/剧本导入、去重复用与挂载。

约定：
    - 旧内容一律保留：覆盖只改指针（storyboards.video_url / episodes.video_url），
      旧素材仍留在 assets，挂载历史写入 asset_mounts，旧剧本由 save_script_version 存快照。
    - 导入不自动合成：分镜/剧本变化只把 episodes.video_stale 置 True，成片留给用户手动点合成。
    - 素材去重：先按 (source_platform, source_ref, sha256) 命中同来源同版本，
      再按 sha256 命中任意已有视频素材；命中只复用不重复落盘。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.paths import storage_root
from app.core.response import now
from app.models.asset import Storyboard
from app.models.drama import Drama, Episode
from app.models.import_job import AssetMount, ImportBatch, ImportItem
from app.models.task import Asset
from app.services.media_probe import MediaInfo, probe_media
from app.services.media_store import public_url
from app.services.script_versions import save_script_version

ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
ALLOWED_SCRIPT_EXT = {".txt", ".md", ".markdown"}
MAX_VIDEO_BYTES = 500 * 1024 * 1024
MAX_SCRIPT_BYTES = 2 * 1024 * 1024
MOUNT_MODES = {"episode_film", "storyboard_replace", "storyboard_append"}
MIME_BY_EXT = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".webm": "video/webm",
}
CHUNK = 1024 * 1024


class ImportFailure(Exception):
    """带 HTTP 语义的导入失败；调用方记录失败子项后再抛出 HTTPException。"""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _safe_name(filename: str | None) -> str:
    """只保留展示用文件名，不用于落盘路径。"""
    name = Path(filename or "未命名.txt").name.strip()
    return name[:200] or "未命名"


def parse_storyboard_number(filename: str | None) -> int | None:
    """从文件名推断镜号：shot2 / shot01_test / 第2镜 / 2.mp4。"""
    if not filename:
        return None
    stem = Path(filename).stem
    patterns = (
        r"(?:shot|镜头|第)\s*0*(\d+)\s*镜?$",
        r"(?:shot|镜头)\s*0*(\d+)",
        r"^0*(\d+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, stem, re.IGNORECASE)
        if match and int(match.group(1)) > 0:
            return int(match.group(1))
    return None


def _serialize_item(item: ImportItem) -> dict[str, object]:
    return {
        "id": item.id,
        "kind": item.kind,
        "filename": item.filename,
        "status": item.status,
        "action": item.action,
        "asset_id": item.asset_id,
        "storyboard_id": item.storyboard_id,
        "episode_id": item.episode_id,
        "error_msg": item.error_msg,
        "result": item.result,
        "created_at": item.created_at,
    }


async def _load_batch(session: AsyncSession, batch_id: int) -> ImportBatch:
    batch = await session.scalar(
        select(ImportBatch)
        .where(ImportBatch.id == batch_id)
        .execution_options(populate_existing=True)
    )
    if batch is None:
        raise HTTPException(404, "导入批次不存在")
    return batch


async def batch_detail(session: AsyncSession, batch_id: int) -> dict[str, object]:
    """读取导入批次、目标剧集与逐项结果。"""
    batch = await _load_batch(session, batch_id)
    drama = await session.get(Drama, batch.drama_id)
    episode = await session.get(Episode, batch.episode_id)
    items = list(
        await session.scalars(
            select(ImportItem).where(ImportItem.batch_id == batch.id).order_by(ImportItem.id)
        )
    )
    return {
        "id": batch.id,
        "drama_id": batch.drama_id,
        "episode_id": batch.episode_id,
        "target_mode": batch.target_mode,
        "episode_mode": batch.episode_mode,
        "mount_mode": batch.mount_mode,
        "source_platform": batch.source_platform,
        "drama_created": bool(batch.drama_created),
        "episode_created": bool(batch.episode_created),
        "status": batch.status,
        "summary": batch.summary or {},
        "drama": (
            {
                "id": drama.id,
                "title": drama.title,
                "aspect_ratio": drama.aspect_ratio,
                "total_episodes": drama.total_episodes,
            }
            if drama
            else None
        ),
        "episode": (
            {
                "id": episode.id,
                "episode_number": episode.episode_number,
                "title": episode.title,
                "video_url": episode.video_url,
                "status": episode.status,
                "video_stale": bool(episode.video_stale),
                "script_chars": len(episode.script_content or ""),
            }
            if episode
            else None
        ),
        "items": [_serialize_item(item) for item in items],
        "created_at": batch.created_at,
        "updated_at": batch.updated_at,
    }


async def create_batch(session: AsyncSession, payload: dict[str, object]) -> dict[str, object]:
    """创建导入批次：定位或新建剧/集，确定挂载方式。"""
    target_mode = str(payload.get("target_mode") or "existing")
    if target_mode not in {"existing", "new"}:
        raise HTTPException(422, "target_mode 仅支持 existing 或 new")
    mount_mode = str(payload.get("mount_mode") or "storyboard_append")
    if mount_mode not in MOUNT_MODES:
        raise HTTPException(422, "不支持的挂载方式")
    episode_mode = str(payload.get("episode_mode") or "auto")
    if episode_mode not in {"auto", "existing", "create"}:
        raise HTTPException(422, "episode_mode 仅支持 auto/existing/create")
    episode_number = int(payload.get("episode_number") or 1)
    if episode_number < 1:
        raise HTTPException(422, "集号必须为正整数")
    source_platform = str(payload.get("source_platform") or "manual_upload").strip()[:50] or "manual_upload"
    episode_title = str(payload.get("episode_title") or "").strip()[:200]

    await session.execute(text("BEGIN IMMEDIATE"))
    drama: Drama | None = None
    drama_created = False
    if target_mode == "existing":
        drama_id = payload.get("drama_id")
        if not drama_id:
            raise HTTPException(422, "追加到已有剧时必须选择剧集")
        drama = await session.get(Drama, int(drama_id))
        if drama is None or drama.deleted_at is not None:
            raise HTTPException(404, "剧集不存在")
    else:
        title = str(payload.get("drama_title") or "").strip()
        if not title:
            raise HTTPException(422, "请填写新剧名称")
        duplicate = await session.scalar(
            select(Drama).where(Drama.title == title, Drama.deleted_at.is_(None))
        )
        if duplicate is not None:
            raise HTTPException(409, f"已存在同名剧《{title}》，请改为追加到已有剧")
        aspect_ratio = str(payload.get("aspect_ratio") or "16:9")
        if aspect_ratio not in {"16:9", "9:16"}:
            raise HTTPException(422, "画幅仅支持 16:9 或 9:16")
        drama = Drama(
            title=title,
            description=str(payload.get("description") or "")[:2000] or None,
            aspect_ratio=aspect_ratio,
            total_episodes=1,
            status="draft",
        )
        session.add(drama)
        await session.flush()
        drama_created = True

    episode = await session.scalar(
        select(Episode)
        .where(
            Episode.drama_id == drama.id,
            Episode.episode_number == episode_number,
            Episode.deleted_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )
    episode_created = False
    if episode is not None and episode_mode == "create":
        raise HTTPException(409, f"第 {episode_number} 集已存在，请选择并入已有分集")
    if episode is None and episode_mode == "existing":
        raise HTTPException(404, f"第 {episode_number} 集不存在")
    if episode is None:
        episode = Episode(
            drama_id=drama.id,
            episode_number=episode_number,
            title=episode_title or f"第{episode_number}集",
            status="draft",
            resolution="720p",
            video_stale=False,
        )
        session.add(episode)
        await session.flush()
        episode_created = True
        drama.total_episodes = await session.scalar(
            select(func.count()).select_from(Episode).where(
                Episode.drama_id == drama.id, Episode.deleted_at.is_(None)
            )
        )

    batch = ImportBatch(
        drama_id=drama.id,
        episode_id=episode.id,
        target_mode=target_mode,
        episode_mode=episode_mode,
        mount_mode=mount_mode,
        source_platform=source_platform,
        drama_created=drama_created,
        episode_created=episode_created,
        status="open",
        summary={"ok": 0, "failed": 0, "total": 0},
    )
    session.add(batch)
    await session.flush()
    await session.commit()
    return await batch_detail(session, batch.id)


async def _spool(upload: UploadFile, destination: Path, limit: int, label: str) -> tuple[int, str]:
    """流式写临时文件并计算 sha256，超限立即中止。"""
    digest = hashlib.sha256()
    total = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as stream:
        while True:
            chunk = await upload.read(CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ImportFailure(413, f"{label}超过大小上限（{limit // (1024 * 1024)}MB）")
            digest.update(chunk)
            stream.write(chunk)
    if total == 0:
        raise ImportFailure(422, f"{label}是空文件")
    return total, digest.hexdigest()


def _looks_like_video(head: bytes, extension: str) -> bool:
    if extension in {".mp4", ".mov", ".m4v"}:
        return len(head) >= 12 and head[4:8] == b"ftyp"
    if extension == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    return False


def _video_action(created: bool, previous: str | None, url: str) -> str:
    if previous == url:
        return "already_mounted" if not created else "created"
    if previous:
        return "replaced_mount"
    return "mounted_existing" if not created else "created"


async def _refresh_batch_status(session: AsyncSession, batch_id: int) -> ImportBatch:
    batch = await _load_batch(session, batch_id)
    rows = (
        await session.execute(
            select(ImportItem.status, func.count())
            .where(ImportItem.batch_id == batch_id)
            .group_by(ImportItem.status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    ok = counts.get("ok", 0)
    failed = counts.get("failed", 0)
    total = ok + failed
    batch.summary = {"ok": ok, "failed": failed, "total": total}
    batch.status = (
        "open" if total == 0 else "completed" if failed == 0 else "failed" if ok == 0 else "partial"
    )
    return batch


async def _record_success(
    session: AsyncSession,
    batch: ImportBatch,
    *,
    kind: str,
    filename: str,
    action: str,
    asset_id: int | None,
    storyboard_id: int | None,
    result: dict[str, object],
) -> dict[str, object]:
    item = ImportItem(
        batch_id=batch.id,
        kind=kind,
        filename=filename,
        status="ok",
        action=action,
        asset_id=asset_id,
        storyboard_id=storyboard_id,
        episode_id=batch.episode_id,
        result=result,
    )
    session.add(item)
    await session.flush()
    await _refresh_batch_status(session, batch.id)
    await session.commit()
    return _serialize_item(item)


async def _record_failure(
    session: AsyncSession,
    batch_id: int,
    *,
    kind: str,
    filename: str,
    message: str,
) -> None:
    """导入失败也要留下记录，并用独立事务提交，避免随后的 HTTPException 回滚掉。"""
    await session.rollback()
    batch = await session.get(ImportBatch, batch_id)
    if batch is None:
        return
    session.add(
        ImportItem(
            batch_id=batch_id,
            kind=kind,
            filename=filename,
            status="failed",
            error_msg=message[:500],
        )
    )
    await session.flush()
    await _refresh_batch_status(session, batch_id)
    await session.commit()


async def add_item(
    session: AsyncSession,
    batch_id: int,
    *,
    kind: str,
    upload: UploadFile,
    storyboard_number: int | None = None,
    title: str | None = None,
    source_ref: str | None = None,
    source_platform: str | None = None,
    name: str | None = None,
    description: str | None = None,
    auto_bind: bool = True,
    storyboard_numbers: str | None = None,
    scene_time: str | None = None,
) -> dict[str, object]:
    """导入单个视频、剧本或资产图片（角色/场景/道具）。"""
    if kind not in {"video", "script", "character", "scene", "prop"}:
        raise HTTPException(422, "kind 仅支持 video / script / character / scene / prop")
    filename = _safe_name(upload.filename)
    try:
        await session.execute(text("BEGIN IMMEDIATE"))
        batch = await _load_batch(session, batch_id)
        if kind == "video":
            item = await _ingest_video(
                session, batch, upload, filename,
                storyboard_number=storyboard_number, title=title,
                source_ref=source_ref, source_platform=source_platform,
            )
        elif kind == "script":
            item = await _ingest_script(session, batch, upload, filename)
        else:
            from app.services import import_assets

            item = await import_assets.ingest_asset(
                session, batch, upload, filename, kind,
                name=name, description=description, auto_bind=auto_bind,
                storyboard_numbers=storyboard_numbers, scene_time=scene_time,
            )
        return item
    except ImportFailure as exc:
        await _record_failure(
            session, batch_id, kind=kind, filename=filename, message=exc.message
        )
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 未预期错误也要记录并清理，不能让批次卡在中间态
        await _record_failure(
            session, batch_id, kind=kind, filename=filename, message=f"导入失败：{type(exc).__name__}"
        )
        raise HTTPException(500, "导入失败，请稍后重试") from exc


async def _ingest_video(
    session: AsyncSession,
    batch: ImportBatch,
    upload: UploadFile,
    filename: str,
    *,
    storyboard_number: int | None,
    title: str | None,
    source_ref: str | None,
    source_platform: str | None,
) -> dict[str, object]:
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_VIDEO_EXT:
        raise ImportFailure(415, "仅支持 mp4 / mov / m4v / webm 视频文件")

    # 目标检查放在写素材之前，避免分镜不存在时留下孤儿素材。
    board: Storyboard | None = None
    episode = await session.scalar(
        select(Episode)
        .where(Episode.id == batch.episode_id, Episode.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if episode is None:
        raise ImportFailure(404, "目标分集不存在或已删除")
    if batch.mount_mode == "storyboard_replace":
        number = storyboard_number or parse_storyboard_number(filename)
        if not number or number < 1:
            raise ImportFailure(422, "请填写要替换的分镜镜号（或文件名包含 shot2 / 第2镜）")
        board = await session.scalar(
            select(Storyboard)
            .where(
                Storyboard.episode_id == episode.id,
                Storyboard.storyboard_number == number,
                Storyboard.deleted_at.is_(None),
            )
            .order_by(Storyboard.id)
        )
        if board is None:
            raise ImportFailure(404, f"第 {number} 镜不存在，请改用追加模式或确认镜号")
        storyboard_number = number

    temp_dir = storage_root() / "generated" / "video" / "import" / "_tmp"
    temp = temp_dir / f"{os.getpid()}-{now().replace(':', '').replace('+', '')}-{hashlib.md5(filename.encode()).hexdigest()[:8]}.part"
    try:
        size, checksum = await _spool(upload, temp, MAX_VIDEO_BYTES, "视频")
        with temp.open("rb") as stream:
            head = stream.read(16)
        if not _looks_like_video(head, extension):
            raise ImportFailure(415, "文件内容不是有效的视频（扩展名或文件头不匹配）")

        info: MediaInfo = await probe_media(temp)
        if not info.width or not info.height or not info.duration or info.duration <= 0.1:
            raise ImportFailure(415, "无法识别视频画面信息，可能文件已损坏")

        platform = (source_platform or batch.source_platform or "manual_upload").strip()[:50] or "manual_upload"
        ref = source_ref.strip()[:200] if source_ref and source_ref.strip() else None
        asset, reused, matched_by = await _resolve_asset(
            session, batch, temp, filename, extension, size, checksum, info, platform, ref, title
        )

        probe = {
            "width": info.width,
            "height": info.height,
            "duration": round(info.duration, 3),
            "has_audio": bool(info.has_audio),
            "format": info.format,
        }
        result: dict[str, object] = {
            "url": asset.url,
            "action": "created",
            "matched_by": matched_by if reused else None,
            "reused": reused,
            "probe": probe,
            "video_type": asset.video_type or "imported",
        }
        previous: str | None = None
        created_board = False

        if batch.mount_mode == "episode_film":
            previous = episode.video_url
            action = _video_action(not reused, previous, asset.url or "")
            if previous != asset.url:
                episode.video_url = asset.url
                episode.status = "composed"
                episode.video_stale = False
                if info.duration:
                    episode.duration = round(info.duration)
                session.add(
                    AssetMount(
                        asset_id=asset.id, drama_id=batch.drama_id, episode_id=episode.id,
                        mount_role="episode_video", previous_url=previous, import_batch_id=batch.id,
                    )
                )
            result["action"] = action
            result["previous_video_url"] = previous
            result["video_stale"] = False
        elif board is not None:
            previous = board.video_url
            action = _video_action(not reused, previous, asset.url or "")
            if previous != asset.url:
                board.video_url = asset.url
                board.status = "video_ready"
                asset.storyboard_id = board.id
                asset.storyboard_num = board.storyboard_number
                session.add(
                    AssetMount(
                        asset_id=asset.id, drama_id=batch.drama_id, episode_id=episode.id,
                        storyboard_id=board.id, mount_role="storyboard_video",
                        previous_url=previous, import_batch_id=batch.id,
                    )
                )
                if episode.video_url:
                    episode.video_stale = True
            result["action"] = action
            result["previous_video_url"] = previous
            result["storyboard_id"] = board.id
            result["storyboard_number"] = board.storyboard_number
            result["video_stale"] = bool(episode.video_stale)
        else:  # storyboard_append
            max_number = await session.scalar(
                select(func.max(Storyboard.storyboard_number)).where(
                    Storyboard.episode_id == episode.id, Storyboard.deleted_at.is_(None)
                )
            )
            next_number = int(max_number or 0) + 1
            board = Storyboard(
                episode_id=episode.id,
                storyboard_number=next_number,
                title=(title or Path(filename).stem)[:200],
                description="外部导入镜头",
                duration=round(info.duration) if info.duration else 5,
                video_url=asset.url,
                status="video_ready",
            )
            session.add(board)
            await session.flush()
            created_board = True
            asset.storyboard_id = board.id
            asset.storyboard_num = next_number
            session.add(
                AssetMount(
                    asset_id=asset.id, drama_id=batch.drama_id, episode_id=episode.id,
                    storyboard_id=board.id, mount_role="storyboard_video",
                    previous_url=None, import_batch_id=batch.id,
                )
            )
            if episode.video_url:
                episode.video_stale = True
            result["action"] = "mounted_existing" if reused else "created"
            result["storyboard_id"] = board.id
            result["storyboard_number"] = next_number
            result["storyboard_created"] = created_board
            result["video_stale"] = bool(episode.video_stale)

        item = await _record_success(
            session, batch, kind="video", filename=filename, action=str(result["action"]),
            asset_id=asset.id, storyboard_id=result.get("storyboard_id") if isinstance(result.get("storyboard_id"), int) else None,
            result=result,
        )
        return item
    finally:
        temp.unlink(missing_ok=True)


async def _resolve_asset(
    session: AsyncSession,
    batch: ImportBatch,
    temp: Path,
    filename: str,
    extension: str,
    size: int,
    checksum: str,
    info: MediaInfo,
    platform: str,
    ref: str | None,
    title: str | None,
) -> tuple[Asset, bool, str | None]:
    """按来源版本→内容哈希去重；未命中才落盘登记为新素材。"""
    existing: Asset | None = None
    matched_by: str | None = None
    if ref:
        existing = await session.scalar(
            select(Asset)
            .where(
                Asset.deleted_at.is_(None),
                Asset.drama_id == batch.drama_id,
                Asset.type == "video",
                Asset.source_platform == platform,
                Asset.source_ref == ref,
                Asset.checksum_sha256 == checksum,
            )
            .order_by(Asset.id.desc())
        )
        if existing is not None:
            matched_by = "source_ref"
    if existing is None:
        existing = await session.scalar(
            select(Asset)
            .where(
                Asset.deleted_at.is_(None),
                Asset.drama_id == batch.drama_id,
                Asset.type == "video",
                Asset.checksum_sha256 == checksum,
                Asset.video_type.in_(("imported", "internal")),
            )
            .order_by(Asset.id.desc())
        )
        if existing is not None:
            matched_by = "sha256"
    if existing is not None:
        # 本地文件已丢失时不能复用，否则会挂上失效 URL；按新素材重新落盘。
        if not existing.local_path or (storage_root() / existing.local_path).is_file():
            return existing, True, matched_by
        existing = None
        matched_by = None

    relative = f"generated/video/import/{checksum[:16]}{extension}"
    destination = storage_root() / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        # 同一内容已在磁盘上（例如上次登记失败残留），直接复用文件。
        temp.unlink(missing_ok=True)
    else:
        os.replace(temp, destination)

    version = 1
    if ref:
        max_version = await session.scalar(
            select(func.max(Asset.version)).where(
                Asset.drama_id == batch.drama_id,
                Asset.source_platform == platform,
                Asset.source_ref == ref,
            )
        )
        version = int(max_version or 0) + 1

    asset = Asset(
        drama_id=batch.drama_id,
        episode_id=batch.episode_id,
        name=(title or Path(filename).stem)[:200],
        description=f"外部导入：{filename}"[:200],
        type="video",
        category="imported",
        url=public_url(relative),
        local_path=relative,
        file_size=size,
        mime_type=MIME_BY_EXT.get(extension, "video/mp4"),
        width=info.width,
        height=info.height,
        duration=round(info.duration) if info.duration else None,
        format=info.format,
        video_type="imported",
        source_platform=platform,
        source_ref=ref,
        checksum_sha256=checksum,
        version=version,
        imported_at=now(),
        details={
            "source": "import",
            "original_filename": filename,
            "source_platform": platform,
            "source_ref": ref,
            "checksum_sha256": checksum,
            "imported_at": now(),
            "probe": {
                "width": info.width,
                "height": info.height,
                "duration": round(info.duration, 3) if info.duration else None,
                "has_audio": bool(info.has_audio),
                "tool": info.probe_tool,
            },
        },
    )
    session.add(asset)
    await session.flush()
    return asset, False, None


async def _ingest_script(
    session: AsyncSession, batch: ImportBatch, upload: UploadFile, filename: str
) -> dict[str, object]:
    """导入剧本文本：存原文同时自动保存旧稿快照；不自动触发拆解。"""
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_SCRIPT_EXT:
        raise ImportFailure(422, "剧本仅支持 txt / md 纯文本文件")
    temp_dir = storage_root() / "generated" / "script" / "_tmp"
    temp = temp_dir / f"{os.getpid()}-{hashlib.md5(filename.encode()).hexdigest()[:8]}.part"
    try:
        size, _ = await _spool(upload, temp, MAX_SCRIPT_BYTES, "剧本")
        raw = temp.read_bytes()
    finally:
        temp.unlink(missing_ok=True)
    if b"\x00" in raw:
        raise ImportFailure(422, "剧本文件不是纯文本，请导出为 txt/md 后再上传")
    text_content: str | None = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text_content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text_content is None:
        raise ImportFailure(422, "无法识别剧本文件编码，请另存为 UTF-8")
    text_content = text_content.replace("\r\n", "\n").replace("\r", "\n")
    if not text_content.strip():
        raise ImportFailure(422, "剧本内容为空")

    episode = await session.scalar(
        select(Episode)
        .where(Episode.id == batch.episode_id, Episode.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    if episode is None:
        raise ImportFailure(404, "目标分集不存在或已删除")
    previous = episode.script_content or ""
    changed = previous != text_content
    await save_script_version(session, episode, text_content)
    if changed and episode.video_url:
        board_count = await session.scalar(
            select(func.count()).select_from(Storyboard).where(
                Storyboard.episode_id == episode.id, Storyboard.deleted_at.is_(None)
            )
        )
        if board_count:
            episode.video_stale = True
    result = {
        "action": "script_saved" if changed else "already_saved",
        "chars": len(text_content),
        "previous_chars": len(previous),
        "script_changed": changed,
        "video_stale": bool(episode.video_stale),
        "file_size": size,
    }
    return await _record_success(
        session, batch, kind="script", filename=filename,
        action="script_saved" if changed else "already_saved",
        asset_id=None, storyboard_id=None, result=result,
    )
