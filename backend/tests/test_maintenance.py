"""备份和恢复演练，数据库及素材始终位于临时目录。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from app.config import settings
from app.maintenance import backup, restore


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """准备模拟工作室，密钥文件必须留在原目录。"""
    data = tmp_path / "source"
    assets = data / "static" / "剧集"
    assets.mkdir(parents=True)
    (assets / "1.mp4").write_bytes(b"clip")
    (data / ".env").write_text("private", encoding="utf-8")
    db = data / "custom.sqlite3"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE episodes (id INTEGER PRIMARY KEY)")
    monkeypatch.setattr(settings, "SQLITE_PATH", str(db))
    monkeypatch.setattr(settings, "STORAGE_PATH", str(data / "static"))
    return data


def test_backup_wal_and_restore(source: Path, tmp_path: Path) -> None:
    """快照涵盖仍在 WAL 中的已提交记录及中文素材名，不包含旁边的配置。"""
    snapshot = tmp_path / "snapshot"
    with closing(sqlite3.connect(source / "custom.sqlite3")) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("INSERT INTO episodes VALUES (1)")
        conn.commit()
        backup(snapshot)
        conn.execute("INSERT INTO episodes VALUES (2)")
        conn.commit()
    restored = tmp_path / "restored"
    restore(snapshot, restored)
    with closing(sqlite3.connect(restored / "ai-drama.sqlite3")) as conn:
        assert conn.execute("SELECT * FROM episodes").fetchall() == [(1,)]
    assert (restored / "static" / "剧集" / "1.mp4").read_bytes() == b"clip"
    assert sorted(p.name for p in snapshot.iterdir()) == [
        "ai-drama.sqlite3",
        "manifest.json",
        "static",
    ]
    assert not (restored / ".env").exists()


def test_existing_data_cannot_be_replaced(source: Path, tmp_path: Path) -> None:
    """禁止重复写入已有备份、恢复到原目录、在素材下递归创建副本。"""
    snapshot = tmp_path / "snapshot"
    backup(snapshot)
    with pytest.raises(FileExistsError):
        backup(snapshot)
    with pytest.raises(FileExistsError):
        restore(snapshot, source)
    with pytest.raises(ValueError):
        backup(source / "static" / "copy")
    with pytest.raises(ValueError):
        restore(snapshot, snapshot / "static" / "copy")
    assert (source / ".env").read_text(encoding="utf-8") == "private"


@pytest.mark.parametrize("damage", ["missing", "modified", "added", "manifest", "database"])
def test_restore_checks_every_file(source: Path, tmp_path: Path, damage: str) -> None:
    """校验失败时不留下可误用的半成品目录。"""
    snapshot = tmp_path / "snapshot"
    output = tmp_path / "output"
    backup(snapshot)
    clip = snapshot / "static" / "剧集" / "1.mp4"
    if damage == "missing":
        clip.unlink()
    elif damage == "modified":
        clip.write_bytes(b"damaged")
    elif damage == "added":
        (clip.parent / "extra").write_bytes(b"extra")
    elif damage == "database":
        (snapshot / "ai-drama.sqlite3").write_bytes(b"broken")
    else:
        manifest = snapshot / "manifest.json"
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        payload["sha256"]["../other"] = "unknown"
        manifest.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        restore(snapshot, output)
    assert not output.exists()
    assert not (tmp_path / "other").exists()
    assert not list(tmp_path.glob(".ys-drama-*"))


def test_no_missing_source_created(source: Path, tmp_path: Path) -> None:
    """路径配错时拒绝生成空数据库。"""
    db = source / "custom.sqlite3"
    db.unlink()
    with pytest.raises(FileNotFoundError):
        backup(tmp_path / "empty")
    assert not db.exists()
