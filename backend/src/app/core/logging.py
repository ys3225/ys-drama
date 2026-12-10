"""日志配置：结构化日志 + URL 脱敏。

任务日志统一走 log_task_*，输出带 task_id 前缀，方便在日志里 grep 单个任务。
"""

from __future__ import annotations

import logging
import re
import sys
from typing import Final

from app.config import settings

logger: logging.Logger = logging.getLogger(settings.APP_NAME)

_SENSITIVE_QUERY: Final[re.Pattern[str]] = re.compile(
    r"(?i)([?&](?:api[_-]?key|token|secret|authorization)=)[^&\s]+"
)


def configure_logging(level: int = logging.INFO) -> None:
    """配置根日志；重复调用不会叠加 handler。"""
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    root.addHandler(handler)
    root.setLevel(level)


def mask_url(url: str) -> str:
    """抹掉 URL 里的密钥类查询参数，避免 Key 泄漏到日志。"""
    return _SENSITIVE_QUERY.sub(r"\1***", url)


def log_task_start(task_id: int, message: str) -> None:
    """记录任务开始。"""
    logger.info("[task:%s] START %s", task_id, message)


def log_task_progress(task_id: int, message: str) -> None:
    """记录任务进度。"""
    logger.info("[task:%s] PROGRESS %s", task_id, message)


def log_task_success(task_id: int, message: str) -> None:
    """记录任务成功。"""
    logger.info("[task:%s] SUCCESS %s", task_id, message)


def log_task_error(task_id: int, message: str) -> None:
    """记录任务失败。"""
    logger.error("[task:%s] ERROR %s", task_id, message)
