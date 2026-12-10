"""统一路径解析：所有磁盘路径从这里取，避免散落的 magic path。

目录约定（均相对 backend 根目录）：
    ../data/ai-drama.sqlite3   数据库
    ../data/static             生成的图片/视频等静态资源
    workspace/                 提示词与技能（只读资源）
    ../data/backups            SQLite 定时备份
"""

from __future__ import annotations

from pathlib import Path

from app.config import settings


def backend_root() -> Path:
    """backend 根目录。"""
    return settings.backend_root


def database_path() -> Path:
    """SQLite 文件绝对路径。"""
    return settings.resolve_path(settings.SQLITE_PATH)


def data_root() -> Path:
    """数据根目录（数据库所在目录）。"""
    return database_path().parent


def storage_root() -> Path:
    """静态资源根目录。"""
    return settings.resolve_path(settings.STORAGE_PATH)


def workspace_root() -> Path:
    """提示词/技能资源根目录。"""
    return settings.resolve_path(settings.WORKSPACE_PATH)


def backup_root() -> Path:
    """数据库备份目录。"""
    return data_root() / "backups"


def ensure_runtime_dirs() -> None:
    """启动前创建所有运行时目录，保证首次启动零手工干预。"""
    for path in (data_root(), storage_root(), backup_root()):
        path.mkdir(parents=True, exist_ok=True)
