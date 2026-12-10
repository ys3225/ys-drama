"""路径遍历防护：所有来自用户/数据库的相对路径必须经此校验。

agent_bindings 的 prompt_path / skill_paths 可在设置页编辑，若不校验，
攻击者可填 ../../etc/passwd 读取 workspace 之外的文件（CWE-22）。
"""

from __future__ import annotations

from pathlib import Path

from app.config import settings
from app.core.paths import workspace_root


class PathGuardError(ValueError):
    """路径越过允许根目录时抛出。"""


def safe_resolve(relative_path: str, root: Path | None = None) -> Path:
    """解析并校验路径，保证结果位于 root 之内。

    Args:
        relative_path: 相对路径（绝对路径一律拒绝）
        root: 允许的根目录，默认是 workspace 根目录

    Returns:
        校验通过的绝对路径

    Raises:
        PathGuardError: 路径为绝对路径，或 resolve 后越出 root
    """
    base = (root or workspace_root()).resolve()
    raw = Path(relative_path)
    if raw.is_absolute():
        msg = f"禁止使用绝对路径: {relative_path}"
        raise PathGuardError(msg)

    candidate = (base / raw).resolve()
    if not candidate.is_relative_to(base):
        msg = f"路径越出允许目录: {relative_path}"
        raise PathGuardError(msg)
    return candidate


def workspace_relative(path: Path) -> str:
    """把绝对路径转为 workspace 相对路径（用于入库）。"""
    return path.resolve().relative_to(workspace_root().resolve()).as_posix()


def storage_relative(path: Path) -> str:
    """把绝对路径转为 static 相对路径（用于入库）。"""
    root = settings.resolve_path(settings.STORAGE_PATH)
    return path.resolve().relative_to(root).as_posix()
