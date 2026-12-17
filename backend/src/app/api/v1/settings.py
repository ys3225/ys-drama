"""设置页 API：AI 配置 / 厂商预设 / 风格预设 / 应用设置 / Agent 绑定。

安全要点：
    - api_key 写入前 encrypt_secret 加密，读出只给尾 4 位（api_key_tail）
    - agent_bindings 的 prompt_path / skill_paths 写入前经 safe_resolve 校验，
      拒绝绝对路径与 ../ 越界，防目录遍历（CWE-22）
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import IntegrityError

from app.adapters.registry import available_providers
from app.core.path_guard import PathGuardError, safe_resolve
from app.core.response import ok
from app.core.security import InvalidTokenError, decrypt_secret, encrypt_secret
from app.dependencies import SessionDep
from app.models.agent import AgentBinding
from app.models.config import AIServiceConfig, AppSetting, StylePreset
from app.models.drama import Drama, Episode
from app.models.task import SysTask
from app.repositories.config import (
    AgentBindingRepository,
    AIServiceConfigRepository,
    AIServiceProviderRepository,
    AppSettingRepository,
    StylePresetRepository,
)
from app.schemas.config import (
    AgentBindingOut,
    AgentBindingUpdate,
    AIServiceConfigCreate,
    AIServiceConfigOut,
    AIServiceConfigUpdate,
    AIServiceProviderOut,
    AppSettingOut,
    AppSettingUpdate,
    StylePresetCreate,
    StylePresetOut,
    StylePresetUpdate,
)
from app.services.ai_config import ConfigNotFoundError, validate_service_url

router = APIRouter(prefix="/settings", tags=["settings"])

_VALID_SERVICE_TYPES = frozenset({"text", "image", "video"})


def _mask_tail(cipher: str) -> str:
    """解密取尾 4 位用于展示；密文损坏时返回占位符而非抛错。"""
    try:
        plain = decrypt_secret(cipher)
    except InvalidTokenError:
        return "****"
    return plain[-4:] if len(plain) > 4 else "****"


def _config_out(entity: AIServiceConfig) -> dict[str, object]:
    data = AIServiceConfigOut.model_validate(entity).model_dump(mode="json")
    data["api_key_tail"] = _mask_tail(entity.api_key)
    return data


def _validate_service_type(value: str | None) -> None:
    if value is not None and value not in _VALID_SERVICE_TYPES:
        msg = f"service_type 必须是 {', '.join(sorted(_VALID_SERVICE_TYPES))} 之一"
        raise HTTPException(status_code=422, detail=msg)


# ---- AI 服务配置 ----
async def _validate_and_select(
    session: SessionDep, entity: AIServiceConfig, new_key: str | None, *, needs_key: bool
) -> None:
    """校验配置与凭据，切换默认值和保存新配置在同一事务完成。"""
    _validate_service_type(entity.service_type)
    if not entity.service_type or not (entity.name or "").strip():
        raise HTTPException(422, "请填写服务类型和名称")
    entity.provider = (entity.provider or "ark").strip().lower()
    if entity.service_type != "text" and entity.provider not in available_providers():
        raise HTTPException(422, "尚未接入该媒体服务")
    if entity.settings:
        try:
            options = json.loads(entity.settings)
            if not isinstance(options, dict):
                raise ValueError
        except ValueError as exc:
            raise HTTPException(422, "额外参数须为有效 JSON 对象") from exc
    if entity.provider == "mock":
        if entity.service_type == "text":
            raise HTTPException(422, "本地测试仅用于图片和视频")
        entity.base_url = "https://mock.invalid"
        entity.api_key = encrypt_secret("")
        entity.model = entity.model or f"mock-{entity.service_type}"
    else:
        entity.base_url = (entity.base_url or "").strip().rstrip("/")
        try:
            validate_service_url(entity.base_url)
        except ConfigNotFoundError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not (entity.model or "").strip():
            raise HTTPException(422, "请填写模型 ID")
        if (new_key or "").strip():
            entity.api_key = encrypt_secret(new_key.strip())
        elif needs_key:
            raise HTTPException(422, "新增配置或更换服务地址时请填写 API Key")
    entity.is_default = bool(entity.is_active and entity.is_default)
    if entity.is_default:
        with session.no_autoflush:
            await session.execute(
                update(AIServiceConfig)
                .where(
                    AIServiceConfig.service_type == entity.service_type,
                    AIServiceConfig.id != entity.id,
                    AIServiceConfig.is_default.is_(True),
                )
                .values(is_default=False)
            )


async def _ensure_idle(session: SessionDep, config_id: int) -> None:
    """在途任务需继续使用提交时的服务配置。"""
    active = await session.scalar(
        select(SysTask.id)
        .where(SysTask.config_id == config_id, SysTask.status.in_(("processing", "submitting")))
        .limit(1)
    )
    if active is not None:
        raise HTTPException(409, "此配置有任务执行中，请等任务完成后再修改")


async def _ensure_unbound(session: SessionDep, config_id: int) -> None:
    """避免分集留下悬空配置。"""
    episode = await session.scalar(
        select(Episode.id)
        .join(Drama, Drama.id == Episode.drama_id)
        .where(
            Drama.deleted_at.is_(None),
            Episode.deleted_at.is_(None),
            or_(Episode.image_config_id == config_id, Episode.video_config_id == config_id),
        )
        .limit(1)
    )
    if episode is not None:
        raise HTTPException(409, f"请先解除分集 #{episode} 的配置绑定")


@router.get("/configs")
async def list_configs(
    session: SessionDep,
    service_type: str | None = None,
) -> dict[str, object]:
    """列出 AI 配置，可按类型过滤；密钥一律脱敏。"""
    _validate_service_type(service_type)
    query = select(AIServiceConfig).order_by(AIServiceConfig.priority.desc(), AIServiceConfig.id)
    if service_type:
        query = query.where(AIServiceConfig.service_type == service_type)
    items = await session.scalars(query)
    return ok([_config_out(item) for item in items])


@router.post("/configs", status_code=status.HTTP_201_CREATED)
async def create_config(
    session: SessionDep,
    payload: AIServiceConfigCreate,
) -> dict[str, object]:
    """新建 AI 配置；明文 api_key 加密后入库。"""
    _validate_service_type(payload.service_type)
    entity = AIServiceConfig(**payload.model_dump(exclude={"api_key"}))
    await _validate_and_select(session, entity, payload.api_key, needs_key=True)
    await AIServiceConfigRepository(session).add(entity)
    return ok(_config_out(entity), "created")


@router.put("/configs/{config_id}")
async def update_config(
    session: SessionDep,
    config_id: int,
    payload: AIServiceConfigUpdate,
) -> dict[str, object]:
    """更新 AI 配置；api_key 留空则保持原密钥不变。"""
    _validate_service_type(payload.service_type)
    # 和任务创建、分集绑定共用写锁，避免检查后才有新任务入队。
    await session.execute(text("BEGIN IMMEDIATE"))
    repo = AIServiceConfigRepository(session)
    entity = await repo.get(config_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")
    await _ensure_idle(session, config_id)
    old_url = entity.base_url.strip().rstrip("/")
    old_provider = (entity.provider or "ark").strip().lower()
    old_type, old_active = entity.service_type, entity.is_active
    for key, value in payload.model_dump(exclude_unset=True, exclude={"api_key"}).items():
        setattr(entity, key, value)
    changed = old_url != (entity.base_url or "").strip().rstrip("/") or old_provider != (
        entity.provider or "ark"
    ).strip().lower()
    if changed or entity.service_type != old_type or (old_active and not entity.is_active):
        with session.no_autoflush:
            await _ensure_unbound(session, config_id)
    await _validate_and_select(session, entity, payload.api_key, needs_key=changed)
    await session.flush()
    return ok(_config_out(entity), "updated")


@router.delete("/configs/{config_id}")
async def delete_config(session: SessionDep, config_id: int) -> dict[str, object]:
    """硬删除 AI 配置（配置域表无软删除）。"""
    await session.execute(text("BEGIN IMMEDIATE"))
    repo = AIServiceConfigRepository(session)
    entity = await repo.get(config_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="配置不存在")
    await _ensure_idle(session, config_id)
    await _ensure_unbound(session, config_id)
    await session.delete(entity)
    await session.flush()
    return ok({"id": config_id}, "deleted")


# ---- 厂商预设 ----
@router.get("/providers")
async def list_providers(session: SessionDep) -> dict[str, object]:
    """列出厂商预设，供新建配置时预填。"""
    items = await AIServiceProviderRepository(session).list(order_by="id")
    return ok([AIServiceProviderOut.model_validate(item).model_dump(mode="json") for item in items])


# ---- 风格预设 ----
@router.get("/styles")
async def list_styles(session: SessionDep) -> dict[str, object]:
    items = await StylePresetRepository(session).list(order_by="sort_order")
    return ok([StylePresetOut.model_validate(item).model_dump(mode="json") for item in items])


@router.post("/styles", status_code=status.HTTP_201_CREATED)
async def create_style(session: SessionDep, payload: StylePresetCreate) -> dict[str, object]:
    repo = StylePresetRepository(session)
    try:
        entity = await repo.add(StylePreset(**payload.model_dump()))
    except IntegrityError as exc:
        msg = "风格标识 value 已存在"
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=msg) from exc
    return ok(StylePresetOut.model_validate(entity).model_dump(mode="json"), "created")


@router.put("/styles/{style_id}")
async def update_style(
    session: SessionDep,
    style_id: int,
    payload: StylePresetUpdate,
) -> dict[str, object]:
    repo = StylePresetRepository(session)
    entity = await repo.get(style_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="风格预设不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(entity, key, value)
    await session.flush()
    return ok(StylePresetOut.model_validate(entity).model_dump(mode="json"), "updated")


@router.delete("/styles/{style_id}")
async def delete_style(session: SessionDep, style_id: int) -> dict[str, object]:
    repo = StylePresetRepository(session)
    entity = await repo.get(style_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="风格预设不存在")
    await session.delete(entity)
    await session.flush()
    return ok({"id": style_id}, "deleted")


# ---- 应用设置 ----
@router.get("/app")
async def list_app_settings(session: SessionDep) -> dict[str, object]:
    items = await AppSettingRepository(session).list(order_by="key")
    return ok([AppSettingOut.model_validate(item).model_dump(mode="json") for item in items])


@router.put("/app/{key}")
async def set_app_setting(
    session: SessionDep,
    key: str,
    payload: AppSettingUpdate,
) -> dict[str, object]:
    """按 key  upsert 应用设置。"""
    repo = AppSettingRepository(session)
    entity = await repo.get_by_key(key)
    if entity is None:
        entity = AppSetting(key=key, value=payload.value)
        await repo.add(entity)
    else:
        entity.value = payload.value
        await session.flush()
    return ok(AppSettingOut.model_validate(entity).model_dump(mode="json"), "saved")


# ---- Agent 绑定 ----
@router.get("/bindings")
async def list_bindings(session: SessionDep) -> dict[str, object]:
    items = await AgentBindingRepository(session).list(order_by="agent_type")
    return ok([AgentBindingOut.model_validate(item).model_dump(mode="json") for item in items])


@router.put("/bindings/{agent_type}")
async def upsert_binding(
    session: SessionDep,
    agent_type: str,
    payload: AgentBindingUpdate,
) -> dict[str, object]:
    """新增或更新 Agent 的 prompt/skill 路径，写入前做路径遍历校验。"""
    try:
        safe_resolve(payload.prompt_path)
        for skill_path in payload.skill_paths:
            safe_resolve(skill_path)
    except PathGuardError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    repo = AgentBindingRepository(session)
    entity = await repo.get_by_type(agent_type)
    if entity is None:
        entity = AgentBinding(
            agent_type=agent_type,
            prompt_path=payload.prompt_path,
            skill_paths=payload.skill_paths,
        )
        await repo.add(entity)
    else:
        entity.prompt_path = payload.prompt_path
        entity.skill_paths = payload.skill_paths
        await session.flush()
    return ok(AgentBindingOut.model_validate(entity).model_dump(mode="json"), "saved")
