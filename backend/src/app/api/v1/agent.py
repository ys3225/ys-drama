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

import httpx
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agents.graphs import run_agent_stream
from app.agents.specs import AgentValidationError
from app.agents.tools.agent_tools import (
    EXTRACTOR_TOOLS,
    PROMPT_GENERATOR_TOOLS,
    SCRIPT_REWRITER_TOOLS,
    STORYBOARD_TOOLS,
)
from app.core.database import AsyncSessionLocal
from app.core.logging import logger
from app.dependencies import SessionDep
from app.models.drama import Episode
from app.services.ai_config import (
    ConfigNotFoundError,
    get_media_config,
    get_text_config_chain,
)
from app.services.llm_client import LLMError
from app.services.script_versions import ScriptConflictError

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
    target_duration: int | None = Field(None, ge=2, le=3600)
    episode_id: int
    config_id: int | None = None
    video_config_id: int | None = Field(
        default=None, description="可选：把视频模型能力告知 Agent，便于控制单段时长"
    )
    content_lang: str = "zh"


class GeneratePromptsIn(BaseModel):
    episode_id: int
    config_id: int | None = None
    content_lang: str = "zh"
    instruction: str | None = Field(
        default=None,
        description="指定要生成提示词的角色/造型卡/场景/道具/分镜 id 与额外要求；留空则处理全部",
    )


def _sse(event: str, data: str) -> str:
    """构造标准 SSE 帧：event: <类型> + data: <文本>。

    文本中原样保留换行（SSE 允许多行 data，前端 useSse 会按 \\n 重新拼接）。
    """
    lines = data.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return f"event: {event}\n" + "".join(f"data: {line}\n" for line in lines) + "\n"


async def _stream_agent(
    episode_id: int,
    config_id: int | None,
    content_lang: str,
    agent_type: str,
    tools_def: list[dict[str, object]],
    user_instruction: str,
    content: str | None = None,
    video_provider: str = "",
    target_duration: int | None = None,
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
                if ep is None or ep.deleted_at is not None:
                    await emit("error", "分集不存在")
                    return
                if content is not None:
                    ep.content = content
                    await session.flush()

                config, fallbacks = await get_text_config_chain(session, "text", config_id)
                await emit("node", f"使用模型 {config.model}")

                async def on_fallback(name: str) -> None:
                    await emit("node", f"主模型限流，已自动切换到备用模型：{name}")

                text = await run_agent_stream(
                    session=session,
                    episode_id=episode_id,
                    drama_id=ep.drama_id,
                    config=config,
                    fallbacks=fallbacks,
                    on_fallback=on_fallback,
                    agent_type=agent_type,
                    tools_def=tools_def,
                    user_instruction=user_instruction,
                    emit=emit,
                    video_provider=video_provider,
                    target_duration=target_duration,
                    lang=content_lang,
                )
                await session.commit()
                await emit("done", text)
            except (
                AgentValidationError,
                ConfigNotFoundError,
                LLMError,
                ScriptConflictError,
            ) as exc:
                await session.rollback()
                await emit("error", str(exc))
            except (httpx.TimeoutException, TimeoutError):
                await session.rollback()
                await emit("error", "模型响应超时，未保存本次生成结果。请检查配置后重试")
            except Exception as exc:  # noqa: BLE001 - SSE 必须兜住所有异常，否则流断裂
                await session.rollback()
                logger.error(
                    "agent %s episode %s failed: %s", agent_type, episode_id, type(exc).__name__
                )
                await emit("error", "处理失败，请稍后重试")
            finally:
                await queue.put(None)

    async def event_stream() -> AsyncIterator[str]:
        task = asyncio.create_task(worker())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    # 供应商思考时间可能超过代理的空闲超时。
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    await task
                    break
                event, data = item
                yield _sse(event, data)
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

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
    if ep is None or ep.deleted_at is not None:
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
    if ep is None or ep.deleted_at is not None:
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
    if ep is None or ep.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")

    video_id = (
        payload.video_config_id if payload.video_config_id is not None else ep.video_config_id
    )
    try:
        video = await get_media_config(session, "video", video_id)
    except ConfigNotFoundError as exc:
        if video_id is not None:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        video = None
    duration = {
        "zhipu": "5 秒或 10 秒（只允许这两档，优先 5 秒）",
        "mock": "2-5 秒",
    }.get(video.provider if video else "", "4-12 秒")
    instruction = (
        f"请读取当前分集的剧本与资产上下文，按叙事节拍拆解为 {duration}的分镜段落，"
        "按 script_scenes 场号依序完整覆盖，每镜用 script_scene 写原场号数字，从第 1 镜连续编号。"
        "并调用 save_storyboards 保存整集分镜（第一批带 replace_existing: true）。"
    )
    if payload.target_duration:
        if video and video.provider == "zhipu" and payload.target_duration % 5:
            raise HTTPException(422, "智谱拆解目标需为 5 秒的倍数")
        instruction += (
            f"所有镜头的 duration 总和必须严格等于 {payload.target_duration} 秒。"
            "优先一场一镜，合并次要动作，避免额外空镜，确保最后一场有足够时间。"
        )
    if video is not None:
        instruction += (
            f"\n\n本次视频模型：{video.model}（{video.provider}）。"
            "请按该模型的时长限制调整段落时长与提示词写法。"
        )
        if video.provider == "zhipu":
            instruction += (
                "每个 video_prompt 最多 512 个字符，用具体外观和动作保持连续性。"
                "每个5秒分镜只写一个【镜头1】，对应一行以0-5秒开头的video_prompt。"
                "下一镜时间从0重新开始，不得使用整集累计时间。"
            )

    return await _stream_agent(
        episode_id=payload.episode_id,
        config_id=payload.config_id,
        content_lang=payload.content_lang,
        agent_type="storyboard_breaker",
        tools_def=STORYBOARD_TOOLS,
        video_provider=video.provider if video else "",
        target_duration=payload.target_duration,
        user_instruction=instruction,
    )


@router.post("/generate-prompts")
async def generate_prompts(
    session: SessionDep, payload: GeneratePromptsIn
) -> StreamingResponse:
    """为角色（含造型卡）/场景/道具生成最终生图提示词，并可按需更新分镜视频提示词。

    通过指令里的 id 精确指定本次要处理的对象；未指定时由 Agent 读取全部关联资产。
    """
    ep = await session.get(Episode, payload.episode_id)
    if ep is None or ep.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="分集不存在")

    base_instruction = (
        "请读取当前分集的角色、场景、道具与已有分镜，为需要出图的对象逐项生成最终提示词并保存。"
        "角色默认造型调用 save_character_final_prompt；角色造型卡调用 "
        "save_character_styling_final_prompt；场景调用 save_scene_final_prompt；"
        "道具调用 save_prop_final_prompt。需要更新视频提示词时调用 update_storyboard，"
        "只传 storyboard_id 和 video_prompt。必须实际调用保存工具。"
    )
    instruction = base_instruction
    if payload.instruction and payload.instruction.strip():
        instruction = f"{payload.instruction.strip()}\n\n{base_instruction}"

    return await _stream_agent(
        episode_id=payload.episode_id,
        config_id=payload.config_id,
        content_lang=payload.content_lang,
        agent_type="prompt_generator",
        tools_def=PROMPT_GENERATOR_TOOLS,
        user_instruction=instruction,
    )
