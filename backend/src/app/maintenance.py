"""停写后备份 SQLite 和素材，校验后仅恢复到全新目录。"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import stat
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings

_DB = "ai-drama.sqlite3"
_MANIFEST = "manifest.json"
_FORMAT = "ys-drama-v1"


@contextmanager
def _stage(target: Path) -> Iterator[Path]:
    """始终在目标旁的私有临时目录中操作，成功后整体发布。"""
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"目标已存在，请指定全新目录：{target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".ys-drama-") as folder:
        staging = Path(folder)
        yield staging
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"目标已存在：{target}")
        staging.rename(target)


def _check_entry(path: Path) -> None:
    """拒绝链接、目录联接和特殊设备，防止复制素材目录以外的内容。"""
    info = path.lstat()
    if (
        not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"不支持链接或特殊文件：{path}")


def _copy_media(source: Path, target: Path) -> None:
    """按实际目录复制素材，不根据清单中的路径读写文件。"""
    _check_entry(source)
    target.mkdir()
    for entry in source.iterdir():
        _check_entry(entry)
        output = target / entry.name
        if entry.is_dir():
            _copy_media(entry, output)
        else:
            shutil.copyfile(entry, output)


def _checksums(folder: Path) -> dict[str, str]:
    """校验暂存数据库并计算全部文件的 SHA-256。"""
    db = folder / _DB
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite 完整性检查失败")
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            raise ValueError("数据库没有表，请确认指定了正确的数据库")
    digests = {}
    for file in folder.rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                digests[file.relative_to(folder).as_posix()] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    return digests


def backup(target: Path) -> None:
    """根据部署配置做 SQLite 在线快照，复制停写的素材并生成清单。"""
    db = settings.resolve_path(settings.SQLITE_PATH)
    media = settings.resolve_path(settings.STORAGE_PATH)
    if target.resolve().is_relative_to(media) or db.is_relative_to(media):
        raise ValueError("数据库和备份目标必须位于素材目录之外")
    if not db.is_file() or not media.is_dir():
        raise FileNotFoundError("未找到数据库或素材目录，请检查 SQLITE_PATH 和 STORAGE_PATH")
    with _stage(target.absolute()) as staging:
        with (
            closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(staging / _DB)) as dest,
        ):
            source.backup(dest)
            dest.execute("PRAGMA journal_mode=DELETE")
        _copy_media(media, staging / "static")
        manifest = {
            "format": _FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "sha256": _checksums(staging),
        }
        (staging / _MANIFEST).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def restore(snapshot: Path, target: Path) -> None:
    """只恢复到全新目录，清单不匹配时丢弃暂存副本。"""
    if target.resolve().is_relative_to(snapshot.resolve()):
        raise ValueError("恢复目标必须位于备份目录之外")
    _check_entry(snapshot / _MANIFEST)
    _check_entry(snapshot / _DB)
    manifest = json.loads((snapshot / _MANIFEST).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format") != _FORMAT:
        raise ValueError("备份清单格式不正确")
    with _stage(target.absolute()) as staging:
        shutil.copyfile(snapshot / _DB, staging / _DB)
        _copy_media(snapshot / "static", staging / "static")
        if _checksums(staging) != manifest.get("sha256"):
            raise ValueError("备份文件缺失、增加或内容变更，校验失败")


def main() -> None:
    """命令行入口，失败时返回非零退出码。"""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    save = commands.add_parser("backup", help="请先停止业务写入，密钥需独立保管")
    save.add_argument("target", type=Path, help="新的备份目录")
    load = commands.add_parser("restore", help="将备份恢复到全新目录")
    load.add_argument("snapshot", type=Path, help="备份目录")
    load.add_argument("target", type=Path, help="新的恢复目录")
    args = parser.parse_args()
    try:
        if args.operation == "backup":
            backup(args.target)
        else:
            restore(args.snapshot, args.target)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(f"校验通过，已写入 {args.target.absolute()}")


if __name__ == "__main__":
    main()
