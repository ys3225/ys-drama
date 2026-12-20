"""外部内容导入 API：批次创建、单文件上传（视频/剧本/资产图片）、
分镜表模板下载与预览提交、批次查询。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.core.response import ok
from app.dependencies import SessionDep
from app.services import storyboard_sheet, video_import

router = APIRouter(prefix="/imports", tags=["imports"])


class BatchCreate(BaseModel):
    """创建导入批次：目标剧/集与挂载方式。"""

    target_mode: Literal["existing", "new"] = "existing"
    drama_id: int | None = None
    drama_title: str | None = None
    description: str | None = None
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    episode_number: int = Field(default=1, ge=1)
    episode_title: str | None = Field(default=None, max_length=200)
    episode_mode: Literal["auto", "existing", "create"] = "auto"
    mount_mode: Literal["episode_film", "storyboard_replace", "storyboard_append"] = (
        "storyboard_append"
    )
    source_platform: str = "manual_upload"


class SheetRowIn(BaseModel):
    """分镜表单行（与预览返回结构兼容；没有的字段保持 None）。"""

    row: int | None = None
    storyboard_number: int | None = None
    script_scene: int | None = None
    title: str | None = None
    location: str | None = None
    time: str | None = None
    shot_type: str | None = None
    angle: str | None = None
    movement: str | None = None
    description: str | None = None
    video_prompt: str | None = None
    image_prompt: str | None = None
    atmosphere: str | None = None
    bgm_prompt: str | None = None
    sound_effect: str | None = None
    result: str | None = None
    duration: int | None = None
    character_names: list[str] | str | None = None
    prop_names: list[str] | str | None = None


class StoryboardSheetCommit(BaseModel):
    """确认导入已预览的分镜表；mode 目前只支持 upsert。"""

    filename: str = "分镜表"
    rows: list[SheetRowIn]
    mode: Literal["upsert"] = "upsert"


@router.get("/templates/storyboards")
async def download_storyboard_template(format: str = "csv") -> Response:
    """下载标准分镜表模板（csv / xlsx / json），带 3 行示例。"""
    fmt = (format or "csv").strip().lower()
    if fmt not in {"csv", "xlsx", "json"}:
        raise HTTPException(422, "模板格式仅支持 csv / xlsx / json")
    try:
        content, media_type, filename = storyboard_sheet.template_bytes(fmt)
    except video_import.ImportFailure as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/storyboards/preview")
async def preview_storyboard_sheet(
    session: SessionDep,
    file: UploadFile = File(...),
    episode_id: int | None = Form(default=None),
    drama_id: int | None = Form(default=None),
) -> dict[str, object]:
    """解析分镜表并逐行校验，返回列映射、动作与错误；不写数据库。"""
    filename = video_import._safe_name(file.filename)
    raw = await file.read(storyboard_sheet.MAX_SHEET_BYTES + 1)
    try:
        preview = await storyboard_sheet.preview_sheet(
            session, raw, filename, episode_id=episode_id, drama_id=drama_id
        )
    except video_import.ImportFailure as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return ok(preview)


@router.post("/batches", status_code=status.HTTP_201_CREATED)
async def create_import_batch(payload: BatchCreate, session: SessionDep) -> dict[str, object]:
    """创建导入批次（已有剧追加或新建剧），集不存在时可自动新建。"""
    detail = await video_import.create_batch(session, payload.model_dump())
    return ok(detail, "created")


@router.get("/batches/{batch_id}")
async def get_import_batch(batch_id: int, session: SessionDep) -> dict[str, object]:
    """读取导入批次与逐项结果，供前端展示报告。"""
    return ok(await video_import.batch_detail(session, batch_id))


@router.post("/batches/{batch_id}/items", status_code=status.HTTP_201_CREATED)
async def upload_import_item(
    batch_id: int,
    session: SessionDep,
    file: UploadFile = File(...),
    kind: str = Form("video"),
    storyboard_number: int | None = Form(default=None),
    title: str | None = Form(default=None),
    source_ref: str | None = Form(default=None),
    source_platform: str | None = Form(default=None),
    name: str | None = Form(default=None),
    description: str | None = Form(default=None),
    auto_bind: bool = Form(default=True),
    storyboard_numbers: str | None = Form(default=None),
    scene_time: str | None = Form(default=None),
) -> dict[str, object]:
    """导入单个文件：视频 / 剧本 / 角色·场景·道具图片；一次一个文件便于逐项展示进度。"""
    item = await video_import.add_item(
        session,
        batch_id,
        kind=kind,
        upload=file,
        storyboard_number=storyboard_number,
        title=title,
        source_ref=source_ref,
        source_platform=source_platform,
        name=name,
        description=description,
        auto_bind=auto_bind,
        storyboard_numbers=storyboard_numbers,
        scene_time=scene_time,
    )
    return ok(item, "ok")


@router.post("/batches/{batch_id}/storyboards", status_code=status.HTTP_201_CREATED)
async def commit_storyboard_sheet(
    batch_id: int, payload: StoryboardSheetCommit, session: SessionDep
) -> dict[str, object]:
    """提交已预览的分镜表：同镜号覆盖文本（保留媒体），新镜号追加；不自动合成。"""
    item = await storyboard_sheet.commit_sheet(
        session, batch_id, payload.model_dump(exclude_none=True)
    )
    return ok(item, "ok")
