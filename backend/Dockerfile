# 后端镜像：FastAPI + ffmpeg（成片拼接与字幕烧录依赖它）
# 构建：docker build -t ai-drama-backend ./backend
FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

# ffmpeg：合成/转码/字幕烧录必需（含 libass）
# fonts-noto-cjk：容器里没有中文字体，libass 会渲染成方框
# curl：compose 的 healthcheck 用
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends \
        ffmpeg \
        fonts-noto-cjk \
        curl \
    && rm -rf /var/lib/apt/lists/*

# 用官方 uv 镜像里的二进制装依赖，比 pip 解析快且与 uv.lock 严格一致
COPY --from=ghcr.io/astral-sh/uv:0.6.8 /uv /usr/local/bin/uv

WORKDIR /app

# 先只拷依赖声明：改代码不会让依赖层失效
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_CONCURRENT_DOWNLOADS=4 UV_HTTP_TIMEOUT=240 uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY workspace ./workspace

ENV PYTHONPATH=/app/src \
    PATH=/app/.venv/bin:$PATH \
    SQLITE_PATH=/data/ai-drama.sqlite3 \
    STORAGE_PATH=/data/static \
    SUBTITLE_FONT="Noto Sans CJK SC"

# 数据目录：SQLite 与生成素材都在这里，必须挂卷，否则重建即丢
VOLUME ["/data"]

EXPOSE 5679

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:5679/api/v1/health || exit 1

# 必须单 worker：任务队列是进程内 asyncio.Queue，多 worker 会各跑一套、互相看不见
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "5679", "--workers", "1"]
