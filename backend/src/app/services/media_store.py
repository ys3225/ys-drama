"""媒体落盘：路径生成、URL 拼装、Asset 记录构造。

约定（与 core/paths 保持一致）：
    storage_root() = backend/../data/static  →  对外 URL 前缀 /static
    文件相对路径 = generated/{image|video}/{task_id}-r{attempt}.{png|mp4}
    重试不复用旧文件名（带 r{attempt}），便于对比与回滚
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from app.core.paths import storage_root
from app.models.task import Asset, SysTask
from app.services.media_probe import MediaInfo

MIME_BY_KIND = {"image": "image/png", "video": "video/mp4"}
EXT_BY_KIND = {"image": "png", "video": "mp4"}
PUBLIC_PREFIX = "/static"


def relative_media_path(task: SysTask, kind: str, attempt: int = 0) -> str:
    """生成媒体文件相对路径（不创建文件）。"""
    extension = EXT_BY_KIND.get(kind, "bin")
    return f"generated/{kind}/{task.id}-r{attempt}.{extension}"


def destination_for(relative: str) -> Path:
    """相对路径 → 绝对路径，并确保父目录存在。"""
    destination = storage_root() / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination


def public_url(relative: str) -> str:
    """相对路径 → 前端可直接访问的 URL（Vite 已代理 /static）。"""
    return f"{PUBLIC_PREFIX}/{relative.lstrip('/')}"


def sha256_file(path: Path) -> str:
    """计算文件摘要（大文件分块读，避免一次性吃满内存）。"""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def build_asset(
    task: SysTask,
    relative: str,
    kind: str,
    info: MediaInfo,
    *,
    placeholder: bool = False,
) -> Asset:
    """按落盘结果构造 Asset 记录（不做 session.add，由调用方统一提交）。"""
    path = destination_for(relative)
    size = path.stat().st_size if path.is_file() else 0
    checksum = await asyncio.to_thread(sha256_file, path) if size else None
    details = {
        "provider": task.provider,
        "model": task.model,
        "task_id": task.id,
        "checksum_sha256": checksum,
        "probe_tool": info.probe_tool,
        "duration_seconds": info.duration,
        "placeholder": placeholder,
    }
    return Asset(
        drama_id=task.drama_id,
        episode_id=None,
        storyboard_id=task.storyboard_id,
        name=f"{'图片' if kind == 'image' else '视频'} #{task.id}",
        description=(task.prompt or "")[:200],
        type=kind,
        category="generated",
        url=public_url(relative),
        local_path=relative,
        file_size=size,
        mime_type=MIME_BY_KIND.get(kind, "application/octet-stream"),
        width=info.width,
        height=info.height,
        duration=int(info.duration) if info.duration else None,
        format=info.format,
        video_type="internal" if kind == "video" else None,
        checksum_sha256=checksum,
        version=1,
        image_gen_id=task.id if kind == "image" else None,
        video_gen_id=task.id if kind == "video" else None,
        details=details,
    )
