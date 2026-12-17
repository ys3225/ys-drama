"""生成任务执行器：状态机 + 提交 + 轮询 + 下载 + 落库。

状态机（与 PLAN 第九节第 3 条一致）：
    processing  —— 已创建，在队列中等待
    submitting  —— worker 已认领，正在提交供应商 / 轮询 / 下载
    completed   —— 素材已落盘并写入 assets
    failed      —— 失败，error_code / error_msg 给出可操作提示

断点续跑的关键约定（防重复计费）：
    - 生图：提交成功立刻把 url 写进 result_url，重跑时直接下载，不重复提交
    - 生视频：提交成功把供应商任务号写进 task_id，重跑时接着轮询，不重复提交
    - 提交已发出但没拿到任务号（进程在请求中途被杀）→ 标记 failed/SUBMIT_UNKNOWN，
      要求人工核对控制台，绝不盲目重提
    - 轮询次数落库（poll_attempts）且阶梯按"任务创建至今"的真实时长算，
      重启后接着走原来的档位，而不是从 5 秒一次重新刷
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.base import AdapterCall, MediaAdapter, MediaRequest, ProviderError
from app.adapters.registry import get_adapter
from app.config import settings
from app.core.database import AsyncSessionLocal
from app.core.path_guard import PathGuardError, safe_resolve
from app.core.paths import storage_root
from app.models.asset import Character, CharacterStyling, Prop, Scene, Storyboard
from app.models.base import utcnow
from app.models.drama import Drama, Episode
from app.models.task import Asset, SysTask
from app.services.ai_config import ConfigNotFoundError, get_media_config
from app.services.media_download import download_media
from app.services.media_probe import probe_media
from app.services.media_store import (
    build_asset,
    destination_for,
    public_url,
    relative_media_path,
)
from app.services.task_queue import task_queue

logger = logging.getLogger(__name__)

STATUS_PROCESSING = "processing"
STATUS_SUBMITTING = "submitting"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
ACTIVE_STATUSES = (STATUS_PROCESSING, STATUS_SUBMITTING)
"""未完成状态；启动恢复与防重复提交都以此为准。"""

FIRST_POLL_COUNT = 6
LATE_POLL_AFTER_SECONDS = 180
MOCK_SCHEME = "mock://"


def poll_interval(attempt: int, elapsed: float) -> float:
    """轮询阶梯：前 6 次 5s → 10s → 3 分钟后 15s（方案指定）。"""
    if attempt <= FIRST_POLL_COUNT:
        return float(settings.VIDEO_POLL_FIRST_SECONDS)
    if elapsed < LATE_POLL_AFTER_SECONDS:
        return float(settings.VIDEO_POLL_MID_SECONDS)
    return float(settings.VIDEO_POLL_LATE_SECONDS)


def parse_iso(value: str | None) -> datetime | None:
    """把库里存的 ISO 字符串解析成带时区的 datetime；脏值返回 None 而不是抛错。

    历史行可能是 naive 时间（早期版本写过），统一按 UTC 解释，
    否则相减时会抛 TypeError 把整个恢复流程带崩。
    """
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


RETRYABLE_STATUSES = (429,)
"""可安全重试的状态码：429 表示"没接单"，重提不会造成重复计费。"""

RETRYABLE_READ_STATUSES = (429, 502, 503, 504)
"""GET 是幂等读，网关抖动也可以重试；POST 不行——那可能已经创建了一单。"""

NON_RETRYABLE_CODES = ("SetLimitExceeded",)
"""额度用尽类错误：退避几秒也不会变好，重试只是白等，直接失败让用户去控制台。"""

MEDIA_OPTION_KEYS = (
    "quality",
    "fps",
    "resolution",
    "ratio",
    "camerafixed",
    "watermark",
    "generate_audio",
    "with_audio",
    "param_style",
)
"""可以透传给适配器的厂商参数。

配置表 settings（JSON）与任务 params 都可以带这些键：配置级放"这套模型的默认
分辨率/比例"，任务级放"这一镜的覆盖值"。两边都得能进到适配器，否则设置页里
填的额外参数就是死字段（早期版本只从任务 params 取，实测发现配置级被丢弃）。
"""


def media_options(
    config_options: dict[str, object], params: dict[str, object]
) -> dict[str, object]:
    """合并配置级与任务级厂商参数，任务级优先。

    Args:
        config_options: `ai_service_configs.settings` 解析出的字典
        params: `sys_task.params`（含 resolution/ratio 等单任务覆盖值）

    Returns:
        仅含 MEDIA_OPTION_KEYS 白名单键的字典，脏值原样保留由适配器校验
    """
    merged = {key: value for key, value in config_options.items() if key in MEDIA_OPTION_KEYS}
    merged.update({key: params[key] for key in MEDIA_OPTION_KEYS if key in params})
    return merged


def media_duration(config_options: dict[str, object], params: dict[str, object]) -> int | None:
    """解析视频时长（秒），任务级优先、配置级兜底。

    `duration` 不走 `media_options`：它在 `MediaRequest` 里是独立字段，适配器要拿它
    算「开关长度预算」（1.x 把 `--duration` 写进 text，截断提示词时不能把开关截掉）。
    但调试期想全站固定跑 4 秒便宜档，又必须能从设置页配置，所以在这一层兜一下。

    Args:
        config_options: `ai_service_configs.settings` 解析出的字典
        params: `sys_task.params`（含单任务覆盖值）

    Returns:
        合法整数秒；都不是整数时返回 None（适配器回落到自己的默认值）
    """
    for source in (params, config_options):
        value = source.get("duration")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def error_code_of(body: object) -> str | None:
    """从供应商错误体里取业务错误码（形如 {"error": {"code": "..."}}）。"""
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict):
        raw = error.get("code")
        return raw if isinstance(raw, str) else None
    return None


def should_retry(status_code: int, method: str, body: object = None) -> bool:
    """判断这次失败值不值得自动重试。

    生图/生视频的提交是 POST 且计费：只有在供应商明确"拒绝服务"（429）时
    才敢重发；502/503/504 意味着请求可能已被处理，盲重试会重复扣费，
    所以只对幂等的 GET 轮询放开。额度用尽（SetLimitExceeded）也不重试。
    """
    if method.upper() == "GET":
        return status_code in RETRYABLE_READ_STATUSES
    if status_code in RETRYABLE_STATUSES:
        return error_code_of(body) not in NON_RETRYABLE_CODES
    return False


def retry_delay(index: int) -> float:
    """第 index 次重试（从 0 起）的等待秒数：指数退避 + 抖动。"""
    base = max(0.0, settings.PROVIDER_RETRY_BACKOFF_SECONDS)
    if base == 0:
        return 0.0
    return base * float(2**index) + random.uniform(0.0, base / 2)


async def run_task(task_id: int) -> None:
    """worker 入口：独占一个 session 跑完整任务，任何异常都不外抛。"""
    async with AsyncSessionLocal() as session:
        runner = TaskRunner(session, task_id)
        try:
            if not await runner.claim():
                return
            async with asyncio.timeout(settings.TASK_TIMEOUT_SECONDS):
                await runner.run()
        except ProviderError as exc:
            await runner.fail(exc.code, exc.message)
        except ConfigNotFoundError as exc:
            await runner.fail("CONFIG_MISSING", str(exc))
        except TimeoutError:
            await runner.fail("TASK_TIMEOUT", "生成超时，可在任务列表重试")
        except Exception:  # noqa: BLE001 - worker 边界必须兜住所有异常
            logger.exception("task %s failed unexpectedly", task_id)
            await runner.fail("TASK_FAILED", "任务执行失败，请查看服务日志")


class TaskRunner:
    """单个任务的执行上下文。"""

    def __init__(self, session: AsyncSession, task_id: int) -> None:
        self.session = session
        self.task_id = task_id
        self.task: SysTask
        self.started_at = time.monotonic()
        self.resumed = False
        """是否接管了上次未跑完的任务（已有供应商任务号或素材地址）。"""

    async def claim(self) -> bool:
        """原子认领排队任务。已提交的任务只能在恢复流程重新排队后认领。"""
        stmt = (
            update(SysTask)
            .where(
                SysTask.id == self.task_id,
                or_(
                    SysTask.status == STATUS_PROCESSING,
                    and_(
                        SysTask.status == STATUS_SUBMITTING,
                        SysTask.stage == "queued",
                        or_(SysTask.task_id != "", SysTask.result_url != ""),
                    ),
                ),
            )
            .values(status=STATUS_SUBMITTING, stage="submitting")
            .returning(SysTask)
        )
        task = await self.session.scalar(stmt)
        if task is None:
            logger.info("task %s already claimed or unavailable", self.task_id)
            return False
        self.task = task
        # 有远端凭据说明上一次已经提交出去了：这是续跑，阶梯时长要接着原来的算
        self.resumed = bool(task.task_id or task.result_url)
        await self.session.commit()
        return True

    # ---------- 计时 ----------

    def _run_elapsed(self) -> float:
        """本次执行已耗时（秒）；用于总超时判定，重启不累计。"""
        return time.monotonic() - self.started_at

    def _ladder_elapsed(self) -> float:
        """轮询阶梯用的已等待时长（秒）。

        续跑时按任务创建时间算：视频生成是供应商侧的挂钟时间，进程重启不会让
        它变快。若按本次启动时间算，重启后又会从 5 秒一次刷起，既浪费接口
        配额也更容易撞限流。
        """
        if self.resumed:
            created = parse_iso(self.task.created_at)
            if created is not None:
                return max(0.0, (datetime.now(UTC) - created).total_seconds())
        return self._run_elapsed()

    async def run(self) -> None:
        """主流程：取配置 → 提交 → 轮询（视频）→ 下载 → 落库。"""
        task = self.task
        if task.result_url and task.provider != "mock":
            # 即使配置已停用或参考图已清理，已经拿到的成品仍可直接取回。
            request = MediaRequest(
                kind="video" if task.type == "video" else "image",
                model=task.model or "",
                prompt=task.prompt or "",
            )
            relative, placeholder = await self._persist(task, task.result_url, request)
            await self._finish_ok(task.result_url, relative, placeholder)
            return
        if not self.resumed and task.storyboard_id and not await self._current_board():
            raise ProviderError("TARGET_CHANGED", "分镜已修改或归档，请从当前分镜重新生成")
        config = await get_media_config(self.session, task.type or "image", task.config_id)
        if (task.provider and task.provider != config.provider) or (
            task.config_base_url and task.config_base_url != config.base_url
        ):
            raise ProviderError("CONFIG_CHANGED", "服务地址或厂商已变化，请恢复原配置或新建任务")
        adapter = get_adapter(task.provider or config.provider)
        task.provider = adapter.name
        task.model = task.model or config.model
        task.config_base_url = config.base_url
        await self.session.commit()

        options = (task.params or {}).get("options")
        request = await self._build_request(
            task,
            task.model or config.model,
            options if isinstance(options, dict) else config.options,
        )
        # 参考图查询会打开读事务，等待供应商前归还连接。
        if self.session.in_transaction():
            await self.session.commit()
        url = await self._acquire_url(adapter, request, config.base_url, config.api_key)
        relative, placeholder = await self._persist(task, url, request)
        await self._finish_ok(url, relative, placeholder)

    # ---------- 请求构造 ----------

    async def _build_request(
        self, task: SysTask, model: str, config_options: dict[str, object]
    ) -> MediaRequest:
        """把任务行翻译成适配器入参；参考图从 assets 表按 id 取本地文件。"""
        params = task.params or {}
        references = (
            [] if self.resumed else await self._local_paths(params.get("reference_asset_ids"))
        )
        first_frame = None
        first_id = params.get("first_frame_asset_id")
        if not self.resumed and isinstance(first_id, int):
            paths = await self._local_paths([first_id])
            first_frame = paths[0] if paths else None
        duration = media_duration(config_options, params)
        size = params.get("size")
        return MediaRequest(
            kind="video" if task.type == "video" else "image",
            prompt=task.prompt or "",
            model=model,
            duration=duration,
            size=size if isinstance(size, str) else None,
            first_frame=first_frame,
            references=tuple(references),
            options=media_options(config_options, params),
        )

    async def _local_paths(self, asset_ids: object) -> list[Path]:
        """资产 id → 本地绝对路径；缺失文件直接报错（生成时必须真有参考图）。"""
        if not isinstance(asset_ids, list) or not asset_ids:
            return []
        paths: list[Path] = []
        for asset_id in asset_ids:
            if not isinstance(asset_id, int):
                continue
            asset = await self.session.get(Asset, asset_id)
            if (
                asset is None
                or not asset.local_path
                or asset.deleted_at
                or asset.type != "image"
                or asset.drama_id != self.task.drama_id
            ):
                raise ProviderError("REFERENCE_MISSING", "参考图资产不存在，请重新生成")
            try:
                path = safe_resolve(asset.local_path, storage_root())
            except PathGuardError as exc:
                raise ProviderError("REFERENCE_MISSING", "参考图文件路径无效") from exc
            if not path.is_file():
                raise ProviderError("REFERENCE_MISSING", "参考图文件已丢失，请重新生成")
            paths.append(path)
        return paths

    # ---------- 提交与轮询 ----------

    async def _acquire_url(
        self, adapter: MediaAdapter, request: MediaRequest, base_url: str, api_key: str
    ) -> str:
        """拿到可下载的素材地址；图片直出，视频轮询。"""
        task = self.task
        if adapter.name == "mock":
            # 统一由适配器产出 mock:// 地址，避免 runner 自己拼前缀导致解析不一致
            result = adapter.parse_generate_response(request, {})
            if not result.url:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "mock 适配器未返回素材地址")
            return result.url

        remote_id = task.task_id or await self._submit(adapter, request, base_url, api_key)
        if request.kind == "image" or not adapter.supports_poll:
            url = task.result_url
            if not url:
                raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商未返回图片地址")
            return url
        return await self._poll(adapter, request, base_url, api_key, remote_id)

    async def _submit(
        self, adapter: MediaAdapter, request: MediaRequest, base_url: str, api_key: str
    ) -> str:
        """提交生成请求，返回视频任务号（图片任务返回空串，url 已写入任务行）。"""
        call = adapter.build_generate_request(request)
        async with self._client(base_url, api_key) as client:
            data = await self._request(client, call)
        result = adapter.parse_generate_response(request, data)
        if result.url:
            self.task.result_url = result.url
        remote_id = result.remote_id or ""
        if remote_id:
            self.task.task_id = remote_id
        self.task.stage = "polling" if remote_id else "downloading"
        await self.session.commit()
        return remote_id

    async def _poll(
        self,
        adapter: MediaAdapter,
        request: MediaRequest,
        base_url: str,
        api_key: str,
        remote_id: str,
    ) -> str:
        """按阶梯间隔轮询直到成功 / 失败 / 超时。"""
        attempt = self.task.poll_attempts or 0
        async with self._client(base_url, api_key) as client:
            while True:
                attempt += 1
                call = adapter.build_poll_request(request, remote_id)
                if call is None:
                    raise ProviderError("PROVIDER_UNSUPPORTED", "该厂商不支持视频轮询")
                data = await self._request(client, call)
                result = adapter.parse_poll_response(data)
                if result.status == "succeeded":
                    if not result.url:
                        raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商未返回视频地址")
                    self.task.poll_attempts = attempt
                    self.task.result_url = result.url
                    self.task.stage = "downloading"
                    await self.session.commit()
                    return result.url
                if result.status == "failed":
                    raise ProviderError(
                        "PROVIDER_VIDEO_FAILED", result.error or "供应商视频任务失败"
                    )
                # 每次轮询后落库：即使下一次提交前进程被杀，重启也知道已经问过几轮
                self.task.poll_attempts = attempt
                await self.session.commit()
                interval = poll_interval(attempt, self._ladder_elapsed())
                if settings.TASK_TIMEOUT_SECONDS - self._run_elapsed() <= interval:
                    raise ProviderError("PROVIDER_TIMEOUT", "视频生成超时，请稍后重试")
                await asyncio.sleep(interval)

    # ---------- 下载与落库 ----------

    async def _persist(self, task: SysTask, url: str, request: MediaRequest) -> tuple[str, bool]:
        """下载素材到 storage 并返回 (相对路径, 是否占位)。"""
        relative = relative_media_path(task, request.kind, self._attempt(task))
        destination = destination_for(relative)
        task.stage = "downloading"
        await self.session.commit()

        if task.provider == "mock" and url.startswith(MOCK_SCHEME):
            from app.adapters.mock_media import materialize, seed_from_url

            placeholder = await asyncio.to_thread(
                materialize, request, destination, seed_from_url(url)
            )
            return relative, placeholder

        await download_media(url, destination, request.kind)
        return relative, False

    @staticmethod
    def _attempt(task: SysTask) -> int:
        """重试次数：写进文件名，避免重试覆盖上次产物，也便于对比效果。"""
        params = task.params or {}
        value = params.get("attempt")
        return value if isinstance(value, int) and value >= 0 else 0

    async def _finish_ok(self, url: str, relative: str, placeholder: bool) -> None:
        """写资产 + 回填关联实体 + 任务置完成，一次提交。"""
        info = await probe_media(destination_for(relative))
        asset = await build_asset(
            self.task, relative, self.task.type or "image", info, placeholder=placeholder
        )
        self.session.add(asset)
        await self.session.flush()
        attached = await self._bind_entity(public_url(relative))
        self.task.status = STATUS_COMPLETED
        self.task.stage = "completed" if attached else "archived"
        self.task.result_url = url
        self.task.local_path = relative
        self.task.completed_at = utcnow()
        self.task.error_code = None
        self.task.error_msg = None
        await self.session.commit()
        logger.info("task %s completed -> %s", self.task.id, relative)

    async def fail(self, code: str, message: str) -> None:
        """置失败并记录可操作提示；持久化本身失败不影响 worker。"""
        try:
            await self.session.rollback()
            task = await self.session.get(SysTask, self.task_id)
            if task is None:
                return
            task.status = STATUS_FAILED
            task.stage = "failed"
            task.error_code = code
            task.error_msg = message
            task.completed_at = utcnow()
            await self.session.commit()
        except Exception:  # noqa: BLE001 - 失败标记不能把 worker 带崩
            logger.exception("task %s: cannot persist failure %s", self.task_id, code)
            return
        logger.warning("task %s failed: %s %s", self.task_id, code, message)

    async def _current_board(self) -> Storyboard | None:
        """校验镜头版本和归属；重新读取数据库，不沿用提交前的缓存。"""
        task = self.task
        stmt = (
            select(Storyboard)
            .join(Episode, Episode.id == Storyboard.episode_id)
            .join(Drama, Drama.id == Episode.drama_id)
            .where(
                Storyboard.id == task.storyboard_id,
                Storyboard.deleted_at.is_(None),
                Episode.deleted_at.is_(None),
                Drama.id == task.drama_id,
                Drama.deleted_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        version = (task.params or {}).get("target_version")
        if version:
            stmt = stmt.where(Storyboard.updated_at == version)
        return await self.session.scalar(stmt)

    async def _bind_entity(self, url: str) -> bool:
        """已修改或删除的目标不再回填，生成结果只存入历史素材。"""
        task = self.task
        if task.storyboard_id:
            board = await self._current_board()
            if board is None:
                return False
            if task.type == "video":
                board.video_url = url
                if board.status == "needs_frame":
                    board.composed_image = None
                board.status = "video_ready"
            else:
                board.composed_image = url
                board.status = "needs_video" if board.video_url else "frame_ready"
            return True
        targets: list[tuple[type, int | None, str]] = [
            (Character, task.character_id, "image_url"),
            (CharacterStyling, task.styling_id, "image_url"),
            (Scene, task.scene_id, "image_url"),
            (Prop, task.prop_id, "image_url"),
        ]
        for model, row_id, field in targets:
            if row_id is None:
                continue
            if task.type != "image":
                return False
            row = await self.session.get(model, row_id)
            if row is not None and not row.deleted_at and row.drama_id == task.drama_id:
                setattr(row, field, url)
                return True
        return False

    # ---------- HTTP ----------

    def _client(self, base_url: str, api_key: str) -> httpx.AsyncClient:
        """独立客户端：认证头只发给供应商 API 域，绝不下发到 CDN。"""
        return httpx.AsyncClient(
            base_url=f"{base_url.rstrip('/')}/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(60.0, connect=10.0),
        )

    async def _request(self, client: httpx.AsyncClient, call: AdapterCall) -> dict[str, object]:
        """执行适配器产出的调用，把供应商错误映射成 ProviderError。

        限流重试策略见 should_retry：只有"确定没被受理"的情况才自动重发，
        需要计费的提交不做盲目重试，宁可失败让用户手动确认。
        """
        # 按厂商选择错误映射：ark/zhipu 的错误码语义不同，文案要对应各自的控制台
        if (self.task.provider or "").strip().lower() == "zhipu":
            from app.adapters.zhipu_media import map_http_error
        else:
            from app.adapters.ark_media import map_http_error

        budget = max(0, settings.PROVIDER_RETRY_MAX)
        response: httpx.Response | None = None
        for index in range(budget + 1):
            try:
                response = await client.request(call.method, call.path, json=call.json)
            except httpx.TimeoutException as exc:
                raise ProviderError("PROVIDER_TIMEOUT", "供应商请求超时，请稍后重试") from exc
            except httpx.RequestError as exc:
                raise ProviderError("PROVIDER_UNREACHABLE", "无法连接供应商，请检查网络") from exc
            if response.status_code < 400:
                break
            try:
                body = response.json()
            except ValueError:
                body = None
            if index < budget and should_retry(response.status_code, call.method, body):
                delay = retry_delay(index)
                logger.warning(
                    "provider %s %s -> %d, retry %d/%d in %.1fs",
                    call.method,
                    call.path,
                    response.status_code,
                    index + 1,
                    budget,
                    delay,
                )
                await asyncio.sleep(delay)
                continue
            raise map_http_error(response.status_code, body)

        if response is None:  # pragma: no cover - 循环至少执行一次，防御性分支
            raise ProviderError("PROVIDER_UNREACHABLE", "供应商无响应")
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商返回了无法解析的响应") from exc
        if not isinstance(data, dict):
            raise ProviderError("PROVIDER_BAD_RESPONSE", "供应商响应格式异常")
        return data

    # ---------- 启动恢复 ----------

    @staticmethod
    async def resume_interrupted() -> int:
        """启动恢复：未完成任务重新入队。

        规则（防重复计费）：
            - 超过 TASK_RECOVER_MAX_AGE_HOURS 的任务不再接管 → failed/TASK_EXPIRED
            - processing → 直接重新入队
            - submitting 且已有 task_id 或 result_url → 重新入队（续轮询/续下载）
            - submitting 且两者皆空 → 判定"提交状态未知"，置失败要求人工核对
        """
        if not settings.TASK_QUEUE_ENABLED or task_queue.closed:
            logger.info("resume: skipped (queue disabled or closed)")
            return 0

        now = datetime.now(UTC)
        max_age = max(0, settings.TASK_RECOVER_MAX_AGE_HOURS) * 3600
        async with AsyncSessionLocal() as session:
            rows = list(
                (await session.execute(select(SysTask).where(SysTask.status.in_(ACTIVE_STATUSES))))
                .scalars()
                .all()
            )
            requeue: list[int] = []
            unknown = 0
            expired = 0
            for task in rows:
                created = parse_iso(task.created_at)
                if max_age and created is not None and (now - created).total_seconds() > max_age:
                    _mark_failed(
                        task,
                        "TASK_EXPIRED",
                        "任务已超过自动恢复时限，手动重试可继续查询已受理的任务",
                    )
                    expired += 1
                    continue
                if task.provider == "mock":
                    # 本地合成没有付费请求和远端任务号，中断后可直接重做。
                    task.status = STATUS_PROCESSING
                if task.status == STATUS_SUBMITTING and not (task.task_id or task.result_url):
                    _mark_failed(
                        task,
                        "SUBMIT_UNKNOWN",
                        "上次提交状态未知，请先在供应商控制台核对后再重试",
                    )
                    unknown += 1
                    continue
                # 续跑时轮询进度保留，处理阶段重置为排队，便于前端区分"等待"与"执行"
                task.stage = "queued"
                requeue.append(task.id)
            await session.commit()

            count = 0
            for task_id in requeue:
                task = await session.get(SysTask, task_id)
                if task is None:
                    continue
                await task_queue.submit(task)
                count += 1
        if count or unknown or expired:
            logger.info(
                "resume: %d requeued, %d marked SUBMIT_UNKNOWN, %d expired",
                count,
                unknown,
                expired,
            )
        return count


def _mark_failed(task: SysTask, code: str, message: str) -> None:
    """把任务置为失败（内存态，由调用方统一提交）。"""
    task.status = STATUS_FAILED
    task.stage = "failed"
    task.error_code = code
    task.error_msg = message
    task.completed_at = utcnow()
