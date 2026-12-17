"""FastAPI 应用入口。

启动时检查部署配置、初始化预设并恢复任务。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import router as v1_router
from app.config import settings
from app.core.access import StudioAccess, access_router
from app.core.database import AsyncSessionLocal, engine, init_db
from app.core.logging import configure_logging, logger
from app.core.paths import ensure_runtime_dirs, storage_root
from app.core.seed import seed_defaults
from app.services.compose import recover_interrupted_compositions
from app.services.task_queue import task_queue
from app.services.task_runner import TaskRunner


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """启动与关闭钩子：建目录 → 建表 → 恢复未完成任务 → 关闭时停队列。"""
    del app  # 当前无外部资源需要持有，显式释放避免 lint 噪音
    settings.validate_deployment()
    configure_logging()
    ensure_runtime_dirs()
    await init_db()
    async with AsyncSessionLocal.begin() as session:
        await seed_defaults(session)
    await recover_interrupted_compositions()
    logger.info("database ready: %s", settings.SQLITE_PATH)
    if settings.TASK_QUEUE_ENABLED:
        # 断电/重启后把未完成任务重新入队；提交状态未知的会被标记待人工核对
        task_queue.start()
        resumed = await TaskRunner.resume_interrupted()
        logger.info("task queue ready, %d task(s) resumed", resumed)
    yield
    if settings.TASK_QUEUE_ENABLED:
        await task_queue.stop()
    await engine.dispose()
    logger.info("service stopped")


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    lifespan=lifespan,
)

# 前端与 API 同源；同一层覆盖 SSE、接口文档和静态素材。
app.add_middleware(StudioAccess)
app.include_router(access_router, prefix=settings.API_PREFIX)
app.include_router(v1_router, prefix=settings.API_PREFIX)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index() -> str:
    """本地开发时提供接口入口。"""
    return '<h1>AI Drama API</h1><a href="/docs">API 文档</a>'


# 静态资源目录在 import 阶段即确保存在，避免 StaticFiles 启动时报目录不存在
ensure_runtime_dirs()
app.mount("/static", StaticFiles(directory=storage_root()), name="static")
