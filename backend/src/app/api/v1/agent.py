"""Agent 调用 API：剧本改写、资产提取，SSE 流式返回进度与结果。

用 fetch + ReadableStream 消费（非 EventSource，因 EventSource 无法带 JWT header）。
SSE 事件类型：
    node  - 阶段/工具进度
    token - 文本片段（打字机）
    done  - 完成，data 为最终文本
    error - 错误，data 为安全提示

注意：SSE 流由后台 task 驱动，必须使用独立的 AsyncSessionLocal 会话，
不能复用请求注入的 session（它会在响应返回后被 FastAPI 关闭）。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.graphs import run_agent_stream
from app.agents.tools.agent_tools import (
    EXTRACTOR_TOOLS,
    SCRIPT_REWRITER_TOOLS,
    STORYBOARD_TOOLS,
)
from app.core.database import AsyncSessionLocal
from app.dependencies import SessionDep
from app.models.drama import Episode
from app.services.ai_config import (
    ConfigNotFoundError,
    get_media_config,
    get_text_config,
)

router = APIRouter(prefix="/agent", tags=["agent"])


class RewriteIn(BaseModel):
    episode_id: int
    content: str | None = Field(
        default=None, description="可选：直接传原文覆盖分集 content"
    )
    config_id: int | None = None
    content_lang: str = "zh"


class ExtractIn(BaseModel):
    episode_id: int
    config_id: int | None = None
    content_lang: str = "zh"


class BreakStoryboardsIn(BaseModel):
    episode_id: int
    config_id: int | None = None
    video_config_id: int | None = Field(
        default=None, description="可选：把视频模型能力告知 Agent，便于控制单段时长"
    )
    content_lang: str = "zh"


def _sse(event: str, data: str) -> str:
    """构造标准 SSE 帧：event: <类型> + data: <文本>。

    文本中原样保留换行（SSE 允许多行 data，前端 useSse 会按 \\n 重新拼接）。
    """
    return f"event: {event}\ndata: {data}\n\n"


async def _stream_agent(
    episode_id: int,
    config_id: int | None,
    content_lang: str,
    agent_type: str,
    tools_def: list[dict[str, object]],
    user_instruction: str,
    content: str | None = None,
) -> StreamingResponse:
    """构造 SSE StreamingResponse，worker 用独立 session 跑 agent。"""
    queue: asyncio.Queue[tuple[str, str] | None] = asyncio.Queue()

    async def emit(event: str, data: str) -> None:
        await queue.put((event, data))

    async def worker() -> None:
        # 独立会话：SSE 生命周期长于请求，不能用注入的 session
        async with AsyncSessionLocal() as session:
            try:
                ep = await session.get(Episode, episode_id)
                if ep is None:
                    await emit("error", "分集不存在")
                    return
                if content is not None:
                    ep.content = content
                    await session.flush()

                config = await get_text_config(session, "text", config_id)
                await emit("node", f"使用模型 {config.model}")
                text = await run_agent_stream(
                    session=session,
                    episode_id=episode_id,
                    drama_id=ep.drama_id,
                    config=config,
                    agent_type=agent_type,
                    tools_def=tools_def,
                    user_instruction=user_instruction,
                    emit=emit,
                    lang=content_lang,
                )
                await session.commit()
                await emit("done", text)
            except ConfigNotFoundError as exc:
                await session.rollback()
                await emit("error", str(exc))
            except Exception as exc:  # noqa: BLE001 - SSE 必须兜住所有异常，否则流断裂
                await session.rollback()
                await emit("error", f"处理失败：{type(exc).__name__}: {exc}")
            finally:
                await queue.put(None)

    async def event_stream() -> AsyncIterator[str]:
        task = asyncio.create_task(worker())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                event, data = item
                yield _sse(event, data)
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/rewrite-script")
async def rewrite_script(session: SessionDep, payload: RewriteIn) -> StreamingResponse:
    """小说 → 格式化剧本。原文取分集 content，可用 content 覆盖。"""
    ep = await session.get(Episode, payload.episode_id)
    if ep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    return await _stream_agent(
        episode_id=payload.episode_id,
        config_id=payload.config_id,
        content_lang=payload.content_lang,
        agent_type="script_rewriter",
        tools_def=SCRIPT_REWRITER_TOOLS,
        user_instruction=(
            "请读取当前分集的小说原文，改写为格式化短剧剧本，"
            "并调用 save_script 保存。"
        ),
        content=payload.content,
    )


@router.post("/extract-assets")
async def extract_assets(session: SessionDep, payload: ExtractIn) -> StreamingResponse:
    """从剧本提取角色/场景/道具，去重后落库并关联到当前集。"""
    ep = await session.get(Episode, payload.episode_id)
    if ep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")
    return await _stream_agent(
        episode_id=payload.episode_id,
        config_id=payload.config_id,
        content_lang=payload.content_lang,
        agent_type="extractor",
        tools_def=EXTRACTOR_TOOLS,
        user_instruction=(
            "请读取当前分集的剧本和已有资产，提取本集角色、场景、道具，"
            "分别调用 save_dedup_characters / save_dedup_scenes / "
            "save_dedup_props 保存。"
        ),
    )


@router.post("/break-storyboards")
async def break_storyboards(
    session: SessionDep, payload: BreakStoryboardsIn
) -> StreamingResponse:
    """把剧本拆解为分镜段落（含视频提示词），整集重新生成（清空旧分镜）。

    提示词规定「用户消息中会告知本次视频模型」，这里尽量从配置表取一条
    视频配置把模型名与时长上限写进指令；取不到就按通用写法，不阻断流程。
    """
    ep = await session.get(Episode, payload.episode_id)
    if ep is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")

    instruction = (
        "请读取当前分集的剧本与资产上下文，按叙事节拍拆解为 8-15 秒的分镜段落，"
        "并调用 save_storyboards 保存整集分镜（第一批带 replace_existing: true）。"
    )
    try:
        video = await get_media_config(session, "video", payload.video_config_id)
    except ConfigNotFoundError:
        video = None
    if video is not None:
        instruction += (
            f"\n\n本次视频模型：{video.model}（{video.provider}）。"
            "请按该模型的时长限制调整段落时长与提示词写法。"
        )

    return await _stream_agent(
        episode_id=payload.episode_id,
        config_id=payload.config_id,
        content_lang=payload.content_lang,
        agent_type="storyboard_breaker",
        tools_def=STORYBOARD_TOOLS,
        user_instruction=instruction,
    )
