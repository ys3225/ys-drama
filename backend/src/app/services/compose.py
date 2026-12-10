"""成片合成：分镜视频拼接 + 字幕烧录。

流程：
    1. 按段落序号取分镜，把 video_url 映射成本地文件（只认 /static 前缀）
    2. 从 description 抽台词/旁白，按**实际视频时长**分配时间轴，生成 ASS
    3. ffmpeg：逐段规范化（scale/pad/setsar/fps）→ concat → subtitles 烧录
    4. 落盘 generated/compose/{episode_id}-r{n}.mp4，写 Asset、回填 Episode.video_url

为什么时间轴用实际时长而不是分镜声明时长：
    模型（尤其 mock）产出的片长常与分镜计划的 duration 不一致。若按计划时长
    排字幕，越往后偏移越大，成片会「说的和写的对不上」。探测实际时长更可靠。

Windows 路径坑（踩过的）：
    subtitles 滤镜的 filename 是滤镜图里的值，盘符冒号会被当成选项分隔符，
    各种反斜杠转义写法在不同 shell 下表现不一。这里的做法是：把 ASS 写进
    独立临时目录，用 cwd 切进去、只传相对文件名，彻底绕开转义问题。
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.ffmpeg import FfmpegMissingError, run_ffmpeg_async
from app.core.paths import storage_root
from app.models.asset import Storyboard
from app.models.drama import Episode
from app.models.task import Asset
from app.services.media_probe import MediaInfo, probe_media
from app.services.media_store import PUBLIC_PREFIX, public_url

SPEECH_CHARS_PER_SECOND = 4.5
"""中文口播速度经验值，用于把台词字数换算成念完所需时间。"""

_CUE_GAP_SECONDS = 0.25
"""两句字幕之间的最小间隔，避免紧贴成一块。"""

_MIN_CUE_SECONDS = 0.8
"""单条字幕最短停留时间。"""

_FALLBACK_SEGMENT_SECONDS = 8.0
"""探测不到时长时的兜底段落时长。"""

_DIALOGUE_RE = re.compile(
    r"(?P<who>[^【】\s：:「」『』]{1,8})\s*说\s*[：:]\s*[「『](?P<text>[^」』]+)[」』]"
)
_NARRATION_RE = re.compile(r"旁白\s*[：:]\s*(?P<text>[^\n【]+)")

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
{style_format}
{style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# ASS 的字段顺序是格式规范硬要求，只能按原样拆行写
_STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour,"
    " OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX,"
    " ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment,"
    " MarginL, MarginR, MarginV, Encoding"
)
_STYLE_LINE = (
    "Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
    "-1,0,0,0,100,100,0,0,1,3,1,2,60,60,48,1"
)
"""白字 + 黑描边 + 底部居中（Alignment=2），MarginV=48 避开安全区。"""


class ComposeError(RuntimeError):
    """合成失败（缺素材、缺 ffmpeg、转码出错）。"""


@dataclass(frozen=True)
class SubtitleCue:
    """一条字幕：起止秒数与文本。"""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Segment:
    """一个待拼接段落：本地文件 + 实际时长 + 字幕文本。"""

    storyboard_id: int
    number: int
    path: Path
    duration: float
    lines: list[str]


@dataclass(frozen=True)
class ComposeResult:
    """合成结果，供 API 返回给前端。"""

    url: str
    relative: str
    duration: float
    width: int | None
    height: int | None
    segments: int
    cues: int
    missing: list[int]


def extract_dialogue(description: str) -> list[str]:
    """按出现顺序抽出台词与旁白文本。

    台词写法固定为「角色名说：「内容」」，旁白写法为「旁白：内容」——这是
    storyboard_breaker 提示词的硬约束，因此可以用正则可靠提取。
    """
    hits: list[tuple[int, str]] = []
    for match in _DIALOGUE_RE.finditer(description or ""):
        text = match.group("text").strip()
        if text:
            hits.append((match.start(), text))
    for match in _NARRATION_RE.finditer(description or ""):
        text = match.group("text").strip()
        if text:
            hits.append((match.start(), text))
    hits.sort(key=lambda item: item[0])
    return [text for _, text in hits]


def build_cues(segments: list[Segment]) -> list[SubtitleCue]:
    """把各段台词摊到绝对时间轴上。

    段内按「字数 ÷ 口播速度」给每条字幕分配时长；若超出该段实际秒数则等比压缩，
    不足则保留自然语速、把余量留作静默（更接近真实表演，不硬拉长）。

    关键：每段的结束时刻就是下一段的开始时刻（拼接后视频严格首尾相接）。
    不能因为句末停顿把游标推过段末——否则从第二段起字幕会持续滞后。
    """
    cues: list[SubtitleCue] = []
    clock = 0.0
    for segment in segments:
        segment_end = clock + segment.duration
        if segment.lines:
            spoken = [
                max(_MIN_CUE_SECONDS, len(text) / SPEECH_CHARS_PER_SECOND)
                for text in segment.lines
            ]
            gaps = _CUE_GAP_SECONDS * (len(spoken) - 1)
            total = sum(spoken) + gaps
            scale = min(1.0, segment.duration / total) if total > 0 else 1.0
            cursor = clock
            for index, text in enumerate(segment.lines):
                length = max(_MIN_CUE_SECONDS, spoken[index] * scale)
                end = min(cursor + length, segment_end)
                cues.append(SubtitleCue(start=cursor, end=max(end, cursor), text=text))
                cursor = end + _CUE_GAP_SECONDS * scale
        clock = segment_end
    return cues


def _ass_time(seconds: float) -> str:
    """秒 → ASS 时间格式 H:MM:SS.cc（厘秒两位）。"""
    total = max(0.0, seconds)
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def _escape_ass(text: str) -> str:
    """转义 ASS 特殊字符：换行用 \\N，花括号会触发覆写标签需换全角。"""
    return (
        text.replace("\\", "＼")
        .replace("{", "（")
        .replace("}", "）")
        .replace("\r\n", "\n")
        .replace("\n", "\\N")
    )


def build_ass(cues: list[SubtitleCue], width: int, height: int) -> str:
    """生成 ASS 字幕文件内容。

    字号按画面高度取比例（约 5%），保证 720p 与 1080p 观感一致。

    字体名走配置而不是写死：Windows 上微软雅黑最稳，Linux 容器里通常只装了
    Noto CJK，写死微软雅黑会让 libass 找不到字体、回退成无中文字形的字体，
    成片字幕变方框。部署时把 SUBTITLE_FONT 改成 "Noto Sans CJK SC" 即可。
    """
    font_size = max(24, round(height * 0.05))
    body = "".join(
        f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},"
        f"Default,,0,0,0,,{_escape_ass(cue.text)}\n"
        for cue in cues
    )
    header = _ASS_HEADER.format(
        width=width,
        height=height,
        style_format=_STYLE_FORMAT,
        style_line=_STYLE_LINE.format(font=settings.SUBTITLE_FONT, size=font_size),
    )
    return header + body


def local_file_for_url(url: str | None) -> Path | None:
    """把 /static/... 的公开地址还原成本地文件路径。

    只认自家静态前缀：远端地址（供应商原链）没下载过，无法参与本地拼接。
    """
    if not url:
        return None
    if not url.startswith(f"{PUBLIC_PREFIX}/"):
        return None
    candidate = storage_root() / url[len(PUBLIC_PREFIX) + 1 :]
    return candidate if candidate.is_file() else None


async def _collect_segments(
    session: AsyncSession, episode_id: int
) -> tuple[list[Segment], list[int]]:
    """取该集所有已生成视频的分镜段落，按序拼装；返回缺失视频的段落号。"""
    boards = list(
        (
            await session.execute(
                select(Storyboard)
                .where(
                    Storyboard.episode_id == episode_id,
                    Storyboard.deleted_at.is_(None),
                )
                .order_by(Storyboard.storyboard_number)
            )
        )
        .scalars()
        .all()
    )
    segments: list[Segment] = []
    missing: list[int] = []
    for board in boards:
        path = local_file_for_url(board.video_url)
        if path is None:
            missing.append(board.storyboard_number)
            continue
        info = await probe_media(path)
        duration = float(info.duration or board.duration or _FALLBACK_SEGMENT_SECONDS)
        segments.append(
            Segment(
                storyboard_id=board.id,
                number=board.storyboard_number,
                path=path,
                duration=duration,
                lines=extract_dialogue(board.description or ""),
            )
        )
    return segments, missing


def _filter_graph(count: int, width: int, height: int, fps: int, ass_name: str) -> str:
    """构造「逐段规范化 → 拼接 → 烧字幕」的 filter_complex 串。

    规范化不能省：不同模型产出的分辨率/像素比/帧率不一致，直接 concat 会
    花屏或时长错乱。scale+pad 保证不变形、setsar 统一像素比、fps 统一帧率。
    """
    parts = [
        f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}[v{index}]"
        for index in range(count)
    ]
    if count == 1:
        source = "[v0]"
    else:
        joined = "".join(f"[v{index}]" for index in range(count))
        parts.append(f"{joined}concat=n={count}:v=1:a=0[cat]")
        source = "[cat]"
    parts.append(f"{source}subtitles={ass_name}[out]")
    return ";".join(parts)


async def compose_episode(
    session: AsyncSession, episode_id: int, attempt: int = 0
) -> ComposeResult:
    """把某集已生成的分镜视频拼成带字幕的成片。

    Args:
        session: 数据库会话
        episode_id: 分集 id
        attempt: 重试序号；不同序号输出不同文件名，便于对比

    Raises:
        ComposeError: 无可用分镜视频、缺 ffmpeg 或转码失败
    """
    episode = await session.get(Episode, episode_id)
    if episode is None:
        raise ComposeError("分集不存在")

    segments, missing = await _collect_segments(session, episode_id)
    if not segments:
        raise ComposeError("该集还没有已生成视频的分镜，请先拆分镜并逐个生成视频")

    width = settings.COMPOSE_WIDTH
    height = settings.COMPOSE_HEIGHT
    fps = settings.COMPOSE_FPS
    cues = build_cues(segments)
    ass_content = build_ass(cues, width, height)

    relative = f"generated/compose/{episode_id}-r{attempt}.mp4"
    output = storage_root() / relative
    output.parent.mkdir(parents=True, exist_ok=True)

    # 临时目录 + 相对文件名：绕开 Windows 下 subtitles 滤镜的路径转义问题
    workdir = Path(tempfile.mkdtemp(prefix="compose-"))
    try:
        (workdir / "subtitle.ass").write_text(ass_content, encoding="utf-8")
        args: list[str] = []
        for segment in segments:
            args += ["-i", str(segment.path)]
        args += [
            "-filter_complex",
            _filter_graph(len(segments), width, height, fps, "subtitle.ass"),
            "-map",
            "[out]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-an",
            str(output),
        ]
        try:
            result = await run_ffmpeg_async(
                args, timeout=float(settings.COMPOSE_TIMEOUT_SECONDS), cwd=workdir
            )
        except FfmpegMissingError as exc:
            raise ComposeError(str(exc)) from exc
        if not result.ok or not output.is_file() or output.stat().st_size == 0:
            raise ComposeError(f"ffmpeg 合成失败：{result.tail()}")
    finally:
        # 临时目录只放字幕文件，无论成败都清掉；成片已写到 storage
        shutil.rmtree(workdir, ignore_errors=True)

    info = await probe_media(output)
    await _save_result(session, episode, relative, info, len(segments))
    return ComposeResult(
        url=public_url(relative),
        relative=relative,
        duration=float(info.duration or 0.0),
        width=info.width,
        height=info.height,
        segments=len(segments),
        cues=len(cues),
        missing=missing,
    )


async def _save_result(
    session: AsyncSession,
    episode: Episode,
    relative: str,
    info: MediaInfo,
    segment_count: int,
) -> None:
    """写资产记录并把成片地址回填到分集。"""
    path = storage_root() / relative
    size = path.stat().st_size if path.is_file() else 0
    session.add(
        Asset(
            drama_id=episode.drama_id,
            episode_id=episode.id,
            name=f"成片 第{episode.episode_number}集",
            description=f"{segment_count} 个分镜拼接",
            type="video",
            category="compose",
            url=public_url(relative),
            local_path=relative,
            file_size=size,
            mime_type="video/mp4",
            width=info.width,
            height=info.height,
            duration=int(info.duration) if info.duration else None,
            format=info.format,
            details={"segments": segment_count, "probe_tool": info.probe_tool},
        )
    )
    episode.video_url = public_url(relative)
    episode.status = "composed"
    await session.commit()
