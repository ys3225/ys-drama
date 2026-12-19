"""应用配置：集中读取环境变量，提供全局 settings 单例。

设计意图：
    - 路径在此只做"字符串 → 绝对路径"的解析，不做存在性校验（由 core/paths 负责建目录）
    - 使用 pydantic-settings，环境变量优先级高于 .env 文件，便于容器部署覆盖
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    CHECKPOINT_PATH: str = "../data/workflow-checkpoints.sqlite3"
    """LangGraph 工作流 checkpoint 文件（人工闸门暂停/恢复用，与业务库分开）。"""

    # 单工作室部署。开发模式仅限本机，Compose 强制生产模式。
    APP_ENV: Literal["development", "production"] = "development"
    STUDIO_PASSWORD: str = ""
    PROVIDER_HOSTS: str = "ark.cn-beijing.volces.com"

    def validate_deployment(self) -> None:
        """生产环境禁止沿用示例凭据和关闭队列。"""
        if self.APP_ENV != "production" and not self.STUDIO_PASSWORD:
            return
        if len(self.SECRET_KEY.strip()) < 32 or self.SECRET_KEY == "change-me-to-a-real-fernet-key":
            raise RuntimeError("请在 backend/.env 设置独立随机 SECRET_KEY（至少 32 字符）")
        if len(self.STUDIO_PASSWORD.strip()) < 16 or self.STUDIO_PASSWORD == self.SECRET_KEY:
            raise RuntimeError("请设置独立的 STUDIO_PASSWORD（至少 16 字符）")
        if self.APP_ENV == "production" and not self.TASK_QUEUE_ENABLED:
            raise RuntimeError("生产环境需启用 TASK_QUEUE_ENABLED")

    SECRET_KEY: str = "change-me-to-a-real-fernet-key"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # 公网前缀（视频模型引用本地参考图时使用，留空表示不启用）
    PUBLIC_BASE_URL: str = ""

    # 生成任务（阶段 4）
    TASK_QUEUE_ENABLED: bool = True
    """关掉后不启动后台 worker，仅保留接口（测试/纯接口调试时用）。"""
    TASK_QUEUE_MAX_ACTIVE: int = 200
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
    VOICEOVER_VOICE: str = "zh-CN-YunjianNeural"
    """未提供专属音色的角色所用默认音色（云健：浑厚有力的成年男声）。"""
    VOICEOVER_NARRATION_VOICE: str = "zh-CN-XiaoxiaoNeural"
    """旁白配音音色（晓晓：温润女声）。"""
    VOICEOVER_SPEAKERS: dict[str, str] = {
        "孙悟空": "zh-CN-YunjianNeural",
        "二郎神": "zh-CN-YunyangNeural",
        "太上老君": "zh-CN-YunxiNeural",
        "哪吒": "zh-CN-XiaoyiNeural",
        "巨灵神": "zh-CN-YunjianNeural",
        "老程": "zh-CN-YunyangNeural",  # 沉稳可靠，贴合内敛老厨师
        "小周": "zh-CN-YunxiNeural",   # 活泼阳光青年
        "方评": "zh-CN-YunjianNeural",  # 激情咄咄逼人，贴合挑剔评论家
        "女孩": "zh-CN-XiaoyiNeural",  # 童声
    }
    """按剧本角色名指定 edge-tts 音色，让主要人物各有辨识度。

    云健=浑厚霸气、云扬=沉稳威严、云希=清亮少年；未配置的角色用默认音色。
    """
    VOICEOVER_RATE: str = "+14%"
    """配音语速；合成后时间轴按真实音频长度重排，语速只影响听感。

    中文 edge-tts 默认（+0%）偏慢、像新闻播报，短剧对白需要接近日常
    对话节奏，故整体提速；各角色再按性格二次偏移。
    """
    VOICEOVER_PROSODY: dict[str, dict[str, str]] = {
        "孙悟空": {"rate": "+16%", "pitch": "+14Hz"},
        "二郎神": {"rate": "+4%", "pitch": "-14Hz"},
        "太上老君": {"rate": "-12%", "pitch": "-24Hz"},
        "哪吒": {"rate": "+18%", "pitch": "+10Hz"},
        "巨灵神": {"rate": "+0%", "pitch": "-28Hz"},
        "老程": {"rate": "+4%", "pitch": "-16Hz", "volume": "+2%"},
        "小周": {"rate": "+20%", "pitch": "+8Hz", "volume": "+6%"},
        "方评": {"rate": "+10%", "pitch": "+2Hz", "volume": "+5%"},
        "女孩": {"rate": "+12%", "pitch": "+16Hz", "volume": "+4%"},
        "旁白": {"rate": "+6%", "pitch": "-4Hz", "volume": "+0%"},
    }
    """按角色定制韵律（语速/音高/音量），消除所有台词一个调的机械感。

    音高用 Hz 偏移；值域参考 edge-tts：rate ±100%、pitch ±400Hz、volume ±100%。
    未配置的角色回退到 VOICEOVER_RATE 与中性音高/音量。
    """
    VOICEOVER_EMOTION: bool = True
    """是否按标点做轻度情感起伏（感叹句提气、疑问句上扬）。"""
    VOICEOVER_BED_VOLUME: float = 0.06
    """有配音时环境音效的音量比例。

    智谱 cogvideox-flash 的 with_audio 会生成不可控的幻觉音效（偶发杂音、
    非台词人声），原 0.28 会明显盖过配音。压到 0.06 只保留极轻的厨房底噪，
    让配音成为主体；如需彻底静音改为 0 即可。
    """
    VOICEOVER_GAIN: float = 1.9
    """配音混音增益（配合低 bed 音量，提升人声清晰度）。"""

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
