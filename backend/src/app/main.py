"""FastAPI 应用入口。

启动流程：
    创建目录 → 配置日志 → 建表 → 挂载路由/静态资源
    任务恢复（resume_interrupted_tasks）将在阶段 4 接入任务队列后挂载。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import router as v1_router
from app.config import settings
from app.core.database import init_db
from app.core.logging import configure_logging, logger
from app.core.paths import ensure_runtime_dirs, storage_root
from app.services.task_queue import task_queue
from app.services.task_runner import TaskRunner


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """启动与关闭钩子：建目录 → 建表 → 恢复未完成任务 → 关闭时停队列。"""
    del app  # 当前无外部资源需要持有，显式释放避免 lint 噪音
    configure_logging()
    ensure_runtime_dirs()
    await init_db()
    logger.info("database ready: %s", settings.SQLITE_PATH)
    if settings.TASK_QUEUE_ENABLED:
        # 断电/重启后把未完成任务重新入队；提交状态未知的会被标记待人工核对
        resumed = await TaskRunner.resume_interrupted()
        logger.info("task queue ready, %d task(s) resumed", resumed)
    yield
    if settings.TASK_QUEUE_ENABLED:
        await task_queue.stop()
    logger.info("service stopped")


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    lifespan=lifespan,
)

# 阶段 1 先放开跨域，前端联调零配置；生产部署时收紧为具体域名
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(v1_router, prefix=settings.API_PREFIX)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index() -> HTMLResponse:
    """服务首页：阶段 1 尚无前端，给出可用的 API 入口，避免浏览器访问根路径时 404。"""
    html = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>ai-drama · 服务已运行</title>
  <style>
    body { font-family: -apple-system, "Segoe UI", sans-serif; max-width: 720px;
           margin: 60px auto; padding: 0 20px; color: #1f2937; line-height: 1.7; }
    h1 { color: #2563eb; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 4px; }
    li { margin: 6px 0; }
    .status { color: #059669; font-weight: 600; }
  </style>
</head>
<body>
  <h1>ai-drama · AI 短剧生成平台</h1>
  <p>后端服务状态：<span class="status">运行中</span> · 版本 0.1.0</p>
  <p>当前为阶段 1（后端 API），前端工作台尚未接入。可用入口：</p>
  <ul>
    <li><a href="/docs">交互式 API 文档（Swagger UI）</a></li>
    <li><a href="/redoc">ReDoc 文档</a></li>
    <li><code>/api/v1/health</code> 健康检查</li>
    <li><code>/api/v1/dramas</code> 剧集 CRUD</li>
    <li><code>/api/v1/episodes</code> 分集 CRUD</li>
  </ul>
</body>
</html>"""
    return HTMLResponse(content=html)


# 静态资源目录在 import 阶段即确保存在，避免 StaticFiles 启动时报目录不存在
ensure_runtime_dirs()
app.mount("/static", StaticFiles(directory=storage_root()), name="static")
