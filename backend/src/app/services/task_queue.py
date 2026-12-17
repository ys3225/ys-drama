"""生成任务队列：按 (type, provider, config_id) 分通道，进程内 asyncio 队列 + 并发限流。

为什么这样设计（对应 PLAN 第九节第 3 条）：
    - 不同厂商/配置的配额与速率限制互不干扰，所以按通道隔离，而不是一个全局池
    - 视频生成耗时长、计费贵，通道内默认串行；图片可并发
    - asyncio.Queue 是进程内队列：uvicorn 必须单 worker 部署。
      将来要多 worker 时应改为扫 sys_task 表（表结构已为此预留 task_id/status）

生命周期：
    start() 由 FastAPI lifespan 在启动时调用；stop() 在关闭时取消全部 worker。
    通道 worker 懒创建：第一次有任务入队时才起，避免空跑。
"""

from __future__ import annotations

import asyncio
import logging
import time

from app.config import settings
from app.models.task import SysTask

logger = logging.getLogger(__name__)


def channel_key(task: SysTask) -> str:
    """通道键：同类型同厂商同配置的任务共享并发配额。

    provider 缺失时用 unknown 而不是猜某个厂商：启动恢复可能读到早期/手工
    插入的脏行，若兜底成 "ark" 会把它挂到方舟通道上、白占方舟的并发额度
    （实测踩过：恢复的 mock 任务被记成 image:ark:2）。
    """
    provider = task.provider or "unknown"
    return f"{task.type}:{provider}:{task.config_id or 0}"


def concurrency_for(kind: str) -> int:
    """按任务类型取并发上限。"""
    if kind == "video":
        return max(1, settings.VIDEO_CONCURRENCY)
    return max(1, settings.IMAGE_CONCURRENCY)


def rpm_for(kind: str) -> int:
    """按任务类型取单通道速率上限（次/分钟，0 表示不限）。"""
    value = settings.VIDEO_CHANNEL_RPM if kind == "video" else settings.IMAGE_CHANNEL_RPM
    return max(0, value)


class ChannelRateLimiter:
    """通道级提交间隔控制（令牌间隔版）。

    为什么并发数不够用：厂商限流通常按 RPM 计，开 2 个 worker 同时打过去
    一样会 429；而且 429 是有代价的（重试延迟、可能的账号风控）。所以提交
    前先在通道内串行排队，保证相邻两次提交至少间隔 60/rpm 秒。

    实现要点：
        - 每个通道一把锁 + 一个"下次可提交时刻"，锁只保护时刻推进，不包住提交本身
        - 等待发生在锁内而不是锁外，避免多个 worker 同时算出同一个时刻
        - rpm<=0 直接返回：默认不限速，保持本地开发无感
    """

    def __init__(self) -> None:
        self._next_at: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def acquire(self, key: str, rpm: int) -> float:
        """等到本通道可以提交为止，返回实际等待秒数（便于日志与测试断言）。"""
        if rpm <= 0:
            return 0.0
        interval = 60.0 / rpm
        async with self._lock(key):
            now = time.monotonic()
            ready_at = self._next_at.get(key, now)
            wait = max(0.0, ready_at - now)
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_at[key] = time.monotonic() + interval
            return wait

    def reset(self) -> None:
        """清空所有通道的时刻（关闭队列时调用，避免复用时残留旧等待）。"""
        self._next_at.clear()
        self._locks.clear()


rate_limiter = ChannelRateLimiter()
"""全局单例：通道名与 TaskQueue 一致，两者共享同一套键。"""


class TaskQueue:
    """进程内任务队列。submit 不阻塞调用方，执行发生在 worker 里。"""

    def __init__(self) -> None:
        self._queues: dict[str, asyncio.Queue[int]] = {}
        self._workers: dict[str, list[asyncio.Task[None]]] = {}
        self._kind_by_channel: dict[str, str] = {}
        self._closed = False

    def start(self) -> None:
        """重新打开已完成关闭的队列，支持同一进程重复进入应用生命周期。"""
        self._closed = False

    @property
    def running(self) -> bool:
        """当前活跃 worker 数（用于健康检查与调试）。"""
        return sum(len(workers) for workers in self._workers.values())

    @property
    def closed(self) -> bool:
        """队列是否已关闭；启动恢复据此决定要不要重新入队。"""
        return self._closed

    def _ensure_workers(self, key: str, kind: str) -> None:
        """懒创建通道 worker。"""
        if key in self._workers:
            return
        queue: asyncio.Queue[int] = asyncio.Queue()
        self._queues[key] = queue
        self._kind_by_channel[key] = kind
        self._workers[key] = [
            asyncio.create_task(self._worker(key, queue), name=f"task-queue-{key}-{index}")
            for index in range(concurrency_for(kind))
        ]
        logger.info("task queue channel %s started (concurrency=%d)", key, len(self._workers[key]))

    async def submit(self, task: SysTask) -> str:
        """把任务放入对应通道，返回通道键。"""
        if self._closed:
            raise RuntimeError("任务队列已关闭")
        key = channel_key(task)
        self._ensure_workers(key, task.type or "image")
        await self._queues[key].put(task.id)
        logger.info("task %s queued on %s", task.id, key)
        return key

    async def _worker(self, key: str, queue: asyncio.Queue[int]) -> None:
        """通道 worker：串行消费，异常不杀死循环（否则该通道后续任务全卡死）。

        取到任务后先按通道速率上限等一拍再执行：并发控制的是"同时几个"，
        速率控制的是"多快一个"，厂商限制通常后者更紧。
        """
        from app.services.task_runner import run_task  # 延迟导入避免循环依赖

        while True:
            task_id = await queue.get()
            try:
                await self._throttle(key)
                await run_task(task_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - worker 不能因单任务异常退出
                logger.exception("task %s crashed in worker %s", task_id, key)
            finally:
                queue.task_done()

    async def _throttle(self, key: str) -> None:
        """按通道类型限速；限速失败不能影响主流程。"""
        kind = self._kind_by_channel.get(key, "image")
        try:
            waited = await rate_limiter.acquire(key, rpm_for(kind))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 限速是优化项，出错就放行
            logger.exception("rate limiter failed on %s, continue without throttle", key)
            return
        if waited > 0.05:
            logger.info("channel %s throttled %.1fs", key, waited)

    async def stop(self) -> None:
        """关闭队列：取消所有 worker，等待取消完成。"""
        self._closed = True
        tasks = [task for workers in self._workers.values() for task in workers]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._workers.clear()
        self._queues.clear()
        self._kind_by_channel.clear()
        rate_limiter.reset()
        logger.info("task queue stopped (%d workers cancelled)", len(tasks))


task_queue = TaskQueue()
"""全局单例；接口层与启动恢复共用。"""
