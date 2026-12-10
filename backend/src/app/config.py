"""应用配置：集中读取环境变量，提供全局 settings 单例。

设计意图：
    - 路径在此只做"字符串 → 绝对路径"的解析，不做存在性校验（由 core/paths 负责建目录）
    - 使用 pydantic-settings，环境变量优先级高于 .env 文件，便于容器部署覆盖
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """与 backend/.env.example 一一对应的配置项。"""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # 服务
    APP_NAME: str = "ai-drama"
    API_PREFIX: str = "/api/v1"
    PORT: int = 5679

    # 路径（相对路径按 backend 根目录解析）
    SQLITE_PATH: str = "../data/ai-drama.sqlite3"
    STORAGE_PATH: str = "../data/static"
    WORKSPACE_PATH: str = "workspace"

    # 安全
    SECRET_KEY: str = "change-me-to-a-real-fernet-key"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # 公网前缀（视频模型引用本地参考图时使用，留空表示不启用）
    PUBLIC_BASE_URL: str = ""

    # 生成任务（阶段 4）
    TASK_QUEUE_ENABLED: bool = True
    """关掉后不启动后台 worker，仅保留接口（测试/纯接口调试时用）。"""
    IMAGE_CONCURRENCY: int = 2
    """单通道（type+provider+config）图片并发上限。"""
    VIDEO_CONCURRENCY: int = 1
    """视频生成耗时长且计费高，默认串行。"""
    TASK_TIMEOUT_SECONDS: int = 1800
    """单个生成任务总超时（秒）；超时置为失败，避免永久占位。"""
    VIDEO_POLL_FIRST_SECONDS: int = 5
    """视频轮询前 6 次间隔（秒）。"""
    VIDEO_POLL_MID_SECONDS: int = 10
    """第 7 次起的轮询间隔（秒）。"""
    VIDEO_POLL_LATE_SECONDS: int = 15
    """超过 3 分钟后的轮询间隔（秒）。"""
    IMAGE_CHANNEL_RPM: int = 0
    """单通道图片请求速率上限（次/分钟）；0 表示不限。

    并发数与速率是两件事：商限往往卡 RPM 而不是并发，开几个 worker 一起
    打过去同样会被限流，所以提交前必须按通道做间隔控制。
    """
    VIDEO_CHANNEL_RPM: int = 0
    """单通道视频提交速率上限（次/分钟）；0 表示不限。视频计费贵，通常设 3~6。"""
    PROVIDER_RETRY_MAX: int = 2
    """供应商 429（限流）时的最大重试次数；0 表示不重试。"""
    PROVIDER_RETRY_BACKOFF_SECONDS: float = 2.0
    """退避基数：第 n 次重试等待 base * 2**(n-1) 秒并加抖动。"""
    TASK_RECOVER_MAX_AGE_HOURS: int = 24
    """启动恢复只接管这个时长内的未完成任务。

    更早的任务基本不可能还活着（供应商侧任务早已过期），盲目重新入队只会
    反复轮询到超时、白占通道；直接置失败并提示重试更清晰。
    """
    MEDIA_DOWNLOAD_MAX_BYTES: int = 150 * 1024 * 1024
    """下载素材大小上限，防止异常大文件打爆磁盘。"""
    MEDIA_EXTRA_HOSTS: str = ""
    """额外允许下载的域名后缀，逗号分隔。

    默认只信任火山系 CDN（见 MEDIA_HOST_SUFFIXES）。若部署在自建反代/中转后面，
    在这里显式追加，不要直接改常量——排障时一眼能看出是人为放开的。
    """
    COMPOSE_WIDTH: int = 1280
    """成片宽度：各分镜视频统一缩放/留边到这个尺寸后再拼接。"""
    COMPOSE_HEIGHT: int = 720
    """成片高度。"""
    COMPOSE_FPS: int = 24
    """成片帧率：不同模型产出的视频帧率不一，统一后才能无损 concat。"""
    COMPOSE_TIMEOUT_SECONDS: int = 1800
    """单次合成的 ffmpeg 超时（长片重编码耗时较久）。"""
    SUBTITLE_MAX_CHARS: int = 22
    """单行字幕最大字数，超出自动折行（中文竖屏短剧的经验值）。"""
    SUBTITLE_FONT: str = "Microsoft YaHei"
    """ASS 字幕字体名。

    Windows 本机默认微软雅黑；Linux 容器里通常只有 Noto CJK，必须改成
    "Noto Sans CJK SC"，否则 libass 找不到字形、成片字幕会变方框。
    """

    @property
    def backend_root(self) -> Path:
        """backend 目录的绝对路径。"""
        return Path(__file__).resolve().parents[2]

    def resolve_path(self, raw: str) -> Path:
        """把配置里的路径解析为绝对路径：相对路径基于 backend 根目录。"""
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.backend_root / path
        return path.resolve()

    @property
    def database_url(self) -> str:
        """SQLAlchemy 异步连接串；同时保证数据库父目录存在。"""
        db_path = self.resolve_path(self.SQLITE_PATH)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{db_path.as_posix()}"


MEDIA_HOST_SUFFIXES: tuple[str, ...] = (
    "volces.com",
    "volcengine.com",
    "byteimg.com",
    "ibytedtos.com",
    "volccdn.com",
)
"""允许下载素材的域名后缀。

SSRF 防护：供应商返回的 URL 理论上可指向内网，只信任自家存储域名；
新增已接入的供应商时把它的 CDN 域名补进来。
"""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回配置单例，避免重复读取 .env。"""
    return Settings()


settings = get_settings()
