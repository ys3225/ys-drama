"""成片合成：分镜视频拼接 + 字幕烧录。

流程：
    1. 按段落序号取分镜，把 video_url 映射成本地文件（只认 /static 前缀）
    2. 从 description 抽台词/旁白，按**实际视频时长**分配时间轴，生成 ASS
    3. ffmpeg：逐段规范化（scale/pad/setsar/fps）→ concat → subtitles 烧录
    4. 校验后原子发布独立版本，只有完整且不含测试素材的结果才回填正式成片

为什么时间轴用实际时长而不是分镜声明时长：
    模型（尤其 mock）产出的片长常与分镜计划的 duration 不一致。若按计划时长
    排字幕，越往后偏移越大，成片会「说的和写的对不上」。探测实际时长更可靠。

Windows 路径坑（踩过的）：
    subtitles 滤镜的 filename 是滤镜图里的值，盘符冒号会被当成选项分隔符，
    各种反斜杠转义写法在不同 shell 下表现不一。这里的做法是：把 ASS 写进
    独立临时目录，用 cwd 切进去、只传相对文件名，彻底绕开转义问题。
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.database import AsyncSessionLocal
from app.core.ffmpeg import FfmpegMissingError, run_ffmpeg_async
from app.core.logging import logger
from app.core.paths import storage_root
from app.models.asset import Storyboard
from app.models.base import utcnow
from app.models.drama import Drama, Episode
from app.models.task import Asset, VideoMerge
from app.schemas.edit_plan import EditPlan, ShotEdit
from app.services.continuity import review_episode
from app.services.dialogue import extract_spoken as extract_spoken
from app.services.media_probe import MediaInfo, probe_media
from app.services.media_store import PUBLIC_PREFIX, public_url

SPEECH_CHARS_PER_SECOND = 4.5
"""中文口播速度经验值，用于把台词字数换算成念完所需时间。"""

_CUE_GAP_SECONDS = 0.25
"""两句字幕之间的最小间隔，避免紧贴成一块。"""

_MIN_CUE_SECONDS = 0.8
"""单条字幕最短停留时间。"""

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
    "-1,0,0,0,100,100,0,0,1,3,1,2,{side},{side},{bottom},1"
)
"""白字 + 黑描边 + 底部居中（Alignment=2），按画幅留边 避开安全区。"""


class ComposeError(RuntimeError):
    """合成失败（缺素材、缺 ffmpeg、转码出错）。"""


@dataclass(frozen=True)
class SubtitleCue:
    """一条字幕：起止秒数、文本，以及与之对齐的配音文件。"""

    start: float
    end: float
    text: str
    speaker: str = ""
    voice: Path | None = None
    voice_duration: float | None = None
    pitch: float = 1.0


@dataclass(frozen=True)
class Segment:
    """一个待拼接段落：本地文件 + 实际时长 + 字幕文本。"""

    storyboard_id: int
    number: int
    path: Path
    duration: float
    lines: list[str]
    has_audio: bool = False
    mock: bool = False
    speakers: tuple[str, ...] = ()
    positions: tuple[float, ...] = ()
    overlap: float = 0.0  # 与上一段的叠化时长，按输出帧量化
    planned: int = 0
    trim_start: float = 0
    speed: float = 1.0
    caption: str = ""
    fade_end: bool = False
    insert: Path | None = None
    insert_start: float = 0
    insert_zoom: float = 1.0
    insert_seconds: float = 0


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
    mock_storyboards: list[int]
    voices: int = 0
    silent_shots: tuple[int, ...] = ()
    short_shots: tuple[int, ...] = ()
    dissolves: int = 0
    edit_plan: EditPlan | None = None
    voiceover: bool = False
    blockers: tuple[str, ...] = ()

    @property
    def preview(self) -> bool:
        """有缺失镜头或任何测试素材时仅可预览。"""
        return bool(
            self.missing
            or self.blockers
            or self.mock_storyboards
            or (self.edit_plan and self.edit_plan.preview_only)
        )


def extract_dialogue(description: str) -> list[str]:
    """兼容旧调用：只取台词文本。"""
    return [line.text for line in extract_spoken(description)]


def build_cues(
    segments: list[Segment],
    *,
    voice_durations: list[float] | None = None,
    voice_files: list[Path | None] | None = None,
) -> list[SubtitleCue]:
    """按子镜头排对白，预留后续对白的空间。叠化中点是相邻字幕的分界。"""
    cues: list[SubtitleCue] = []
    clock = 0.0
    flat = 0
    for number, segment in enumerate(segments):
        clock -= segment.overlap
        start = clock + segment.overlap / 2
        end = clock + segment.duration
        if number + 1 < len(segments):
            end -= segments[number + 1].overlap / 2
        lengths = []
        for i, text in enumerate(segment.lines):
            measured = voice_durations[flat + i] if voice_durations else None
            lengths.append(max(_MIN_CUE_SECONDS, measured or len(text) / SPEECH_CHARS_PER_SECOND))
        total = sum(lengths) + _CUE_GAP_SECONDS * max(0, len(lengths) - 1)
        scale = min(1.0, (end - start) / total) if total else 1.0
        remaining = total * scale
        cursor = start
        for i, text in enumerate(segment.lines):
            position = segment.positions[i] if i < len(segment.positions) else 0.0
            desired = clock + position * segment.duration
            cursor = max(cursor, min(desired, end - remaining))
            length = lengths[i] * scale
            cues.append(
                SubtitleCue(
                    start=cursor,
                    end=min(cursor + length, end),
                    text=text,
                    speaker=segment.speakers[i] if i < len(segment.speakers) else "",
                    voice=voice_files[flat] if voice_files else None,
                    voice_duration=voice_durations[flat] if voice_durations else None,
                )
            )
            flat += 1
            advance = length + _CUE_GAP_SECONDS * scale
            cursor += advance
            remaining -= advance
        clock += segment.duration
    return cues


def _add_captions(segments: list[Segment], cues: list[SubtitleCue]) -> list[SubtitleCue]:
    """用段首前后的无对白区间放过场文字，不打断字幕或触发语音合成。"""
    clock = 0.0
    result = list(cues)
    previous_start = 0.0
    for segment in segments:
        clock -= segment.overlap
        boundary = clock + segment.overlap / 2
        if segment.caption:
            left = max(previous_start, boundary - 1.6)
            right = min(clock + segment.duration, boundary + 3.5)
            for cue in result:
                if cue.start < boundary:
                    left = max(left, cue.end + 0.10)
                else:
                    right = min(right, cue.start - 0.10)
            minimum = max(1.0, len(segment.caption) / 7)
            if right - left < minimum:
                raise ComposeError(f"第 {segment.number} 镜过场字幕时间不足，请缩短文字或推迟对白")
            result.append(
                SubtitleCue(left, min(right, left + max(2, minimum * 1.35)), segment.caption)
            )
        previous_start = boundary
        clock += segment.duration
    return sorted(result, key=lambda cue: cue.start)


async def _apply_edits(
    session: AsyncSession, segments: list[Segment], plan: EditPlan, drama_id: int, episode_id: int
) -> list[Segment]:
    """按实测片长量化剪辑点，插镜必须来自该镜头在本剧下的真实视频。"""
    if set(plan.shots) - {seg.storyboard_id for seg in segments}:
        raise ComposeError("剪辑方案包含已失效或缺失的分镜，请重新选择")
    fps = settings.COMPOSE_FPS
    edited: list[Segment] = []
    for i, seg in enumerate(segments):
        edit = plan.shots.get(seg.storyboard_id, ShotEdit())
        head = round(edit.trim_start * fps)
        remaining = round(seg.duration * fps) - head - round(edit.trim_end * fps)
        duration = round(remaining / edit.speed) / fps
        if (edit.trim_start or edit.trim_end) and (remaining < 1 or duration < 0.5):
            raise ComposeError(f"第 {seg.number} 镜裁剪变速后需保留至少 0.5 秒")
        overlap = seg.overlap
        if edit.transition == "cut":
            overlap = 0
        elif edit.transition == "dissolve":
            if not edited or edited[-1].number + 1 != seg.number:
                raise ComposeError(f"第 {seg.number} 镜没有相邻的上一镜，无法叠化")
            overlap = round(fps * 0.25) / fps
        if overlap and min(edited[-1].duration, duration) < 1:
            raise ComposeError(f"第 {seg.number} 镜叠化需要前后镜头至少各 1 秒")
        positions = seg.positions
        if edit.speech_start is not None and seg.lines:
            if edit.speech_start >= duration:
                raise ComposeError(f"第 {seg.number} 镜对白起点超过片长")
            positions = (edit.speech_start / duration, *positions[1:])
        insert = None
        start = length = 0.0
        if edit.insert_asset_id:
            asset = await session.get(Asset, edit.insert_asset_id)
            if (
                not asset
                or asset.deleted_at
                or asset.type != "video"
                or asset.storyboard_id != seg.storyboard_id
                or asset.drama_id != drama_id
                or asset.episode_id not in (None, episode_id)
                or (asset.details or {}).get("provider") == "mock"
                or (asset.details or {}).get("placeholder")
            ):
                raise ComposeError(f"第 {seg.number} 镜的插镜素材无效，请重新选择")
            insert = local_file_for_url(asset.url)
            info = await probe_media(insert) if insert else None
            length = round(edit.insert_seconds * fps) / fps
            if (
                not info
                or not info.width
                or not info.duration
                or insert == seg.path
                or length >= duration
                or length > info.duration + 0.5 / fps
            ):
                raise ComposeError(f"第 {seg.number} 镜插镜文件或截取长度无效")
            start = max(0, info.duration - length)
        edited.append(
            replace(
                seg,
                duration=duration,
                positions=positions,
                trim_start=head / fps,
                speed=edit.speed,
                overlap=overlap,
                caption=edit.caption.strip(),
                fade_end=plan.fade_end and i == len(segments) - 1,
                insert=insert,
                insert_zoom=edit.insert_zoom,
                insert_start=start,
                insert_seconds=length,
            )
        )
    return edited


def _ass_time(seconds: float) -> str:
    """先取整到厘秒，再做分秒进位。"""
    minutes, cs = divmod(round(max(0.0, seconds) * 100), 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{cs // 100:02d}.{cs % 100:02d}"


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

    字号按画面短边取比例（约 5%），竖屏保留足够的横向空间。

    字体名走配置而不是写死：Windows 上微软雅黑最稳，Linux 容器里通常只装了
    Noto CJK，写死微软雅黑会让 libass 找不到字体、回退成无中文字形的字体，
    成片字幕变方框。部署时把 SUBTITLE_FONT 改成 "Noto Sans CJK SC" 即可。
    """
    font_size = max(24, round(min(width, height) * 0.05))
    body = "".join(
        f"Dialogue: 0,{_ass_time(cue.start)},{_ass_time(cue.end)},"
        f"Default,,0,0,0,,{_escape_ass(cue.text)}\n"
        for cue in cues
    )
    header = _ASS_HEADER.format(
        width=width,
        height=height,
        style_format=_STYLE_FORMAT,
        style_line=_STYLE_LINE.format(
            font=settings.SUBTITLE_FONT,
            size=font_size,
            side=round(width * 0.055),
            bottom=round(height * (0.14 if height > width else 0.08)),
        ),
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
    root = storage_root().resolve()
    candidate = (root / url[len(PUBLIC_PREFIX) + 1 :]).resolve()
    return candidate if candidate.is_relative_to(root) and candidate.is_file() else None


@dataclass(frozen=True)
class _Shot:
    """合成输入的不可变快照，防止编码时变更分镜后误发布旧结果。"""

    id: int
    number: int
    url: str | None
    description: str | None
    updated_at: str
    planned: int | None = None
    video_prompt: str | None = None


async def _source_shots(session: AsyncSession, episode_id: int) -> list[_Shot]:
    """按镜头次序读取活跃分镜及其版本。"""
    rows = await session.execute(
        select(
            Storyboard.id,
            Storyboard.storyboard_number,
            Storyboard.video_url,
            Storyboard.description,
            Storyboard.updated_at,
            Storyboard.duration,
            Storyboard.video_prompt,
        )
        .where(Storyboard.episode_id == episode_id, Storyboard.deleted_at.is_(None))
        .order_by(Storyboard.storyboard_number, Storyboard.id)
    )
    return [_Shot(*row) for row in rows]


async def _collect_segments(
    shots: list[_Shot], mock_urls: set[str]
) -> tuple[list[Segment], list[int]]:
    """收集可解码视频；缺文件或探测失败的镜头计为缺失。"""
    segments: list[Segment] = []
    missing: list[int] = []
    spoken_by_shot = {
        shot.id: extract_spoken(shot.description or "", shot.video_prompt or "") for shot in shots
    }
    for shot in shots:
        path = local_file_for_url(shot.url)
        if path is None:
            missing.append(shot.number)
            continue
        info = await probe_media(path)
        if not info.width or not info.height or not info.duration or info.duration <= 0:
            missing.append(shot.number)
            continue
        fps = settings.COMPOSE_FPS
        duration = max(1, round(info.duration * fps)) / fps
        overlap = 0.0
        if (
            segments
            and segments[-1].number + 1 == shot.number
            and (shot.description or "").lstrip().startswith("【叠化】")
            and min(duration, segments[-1].duration) >= 1
        ):
            overlap = round(fps * 0.25) / fps
        segments.append(
            Segment(
                storyboard_id=shot.id,
                number=shot.number,
                path=path,
                duration=duration,
                planned=shot.planned or 0,
                overlap=overlap,
                positions=tuple(line.position for line in spoken_by_shot[shot.id]),
                lines=[line.text for line in spoken_by_shot[shot.id]],
                has_audio=info.has_audio,
                mock=shot.url in mock_urls,
                speakers=tuple(line.speaker for line in spoken_by_shot[shot.id]),
            )
        )
    return segments, missing


def _canvas(aspect: str | None, resolution: str | None) -> tuple[int, int]:
    """按剧集比例和分集分辨率选择偶数尺寸，未另选档位时沿用部署尺寸。"""
    long, short = {
        "480p": (854, 480),
        "1080p": (1920, 1080),
        "2k": (2560, 1440),
    }.get(
        (resolution or "").lower(),
        (
            max(settings.COMPOSE_WIDTH, settings.COMPOSE_HEIGHT),
            min(settings.COMPOSE_WIDTH, settings.COMPOSE_HEIGHT),
        ),
    )
    if aspect == "9:16":
        return short, long
    if aspect == "1:1":
        return short, short
    if aspect in {"3:4", "4:3"}:
        side = round(short * 2 / 3) * 2
        return (short, side) if aspect == "3:4" else (side, short)
    return long, short


def _filter_graph(
    segments: list[Segment],
    cues: list[SubtitleCue],
    width: int,
    height: int,
    fps: int,
) -> tuple[str, str]:
    """统一视频参数并把配音按字幕时间轴铺到环境音上，返回（滤镜图, 音频输出标签）。"""
    parts: list[str] = []
    # 只对明确标记的时间跳跃叠化，其余按组硬切，避免连续对白被溶解。
    insert_index = len(segments)
    groups: list[str] = []
    group_duration = 0.0
    video = audio = ""
    for i, segment in enumerate(segments):
        frames = round(segment.duration * fps)
        parts.append(
            f"[{i}:v:0]trim=start={segment.trim_start:.6f},setpts=(PTS-STARTPTS)/{segment.speed:.6f},"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},"
            f"format=yuv420p,tpad=stop_mode=clone:stop={frames},"
            f"trim=end_frame={frames},settb=1/{fps},setpts=N[base{i}]"
        )
        picture = f"[base{i}]"
        if segment.insert:
            zoom = segment.insert_zoom
            enter = frames - round(segment.insert_seconds * fps)
            parts.append(
                f"[{insert_index}:v:0]trim=start={segment.insert_start:.6f},setpts=PTS-STARTPTS,"
                f"crop=iw/{zoom}:ih/{zoom},"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},"
                f"format=yuva420p,fade=t=in:d=0.18:alpha=1,settb=1/{fps},setpts=N+{enter}[in{i}]"
            )
            parts.append(f"{picture}[in{i}]overlay=shortest=0,settb=1/{fps}[layer{i}]")
            picture = f"[layer{i}]"
            insert_index += 1
        fade = min(0.55, segment.duration / 3) if segment.fade_end else 0.012
        fade_start = max(0, segment.duration - fade)
        video_end = f"fade=t=out:st={fade_start:.6f}:d={fade:.6f}" if segment.fade_end else "null"
        parts.append(f"{picture}{video_end}[v{i}]")
        tempo = f"atempo={segment.speed:.6f}," if segment.speed != 1 else ""
        source = (
            f"[{i}:a:0]atrim=start={segment.trim_start:.6f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=channel_layouts=stereo,{tempo}apad"
            if segment.has_audio
            else "anullsrc=r=48000:cl=stereo"
        )
        parts.append(
            f"{source},atrim=end_sample={round(segment.duration * 48000)},asetpts=N/SR/TB,"
            f"afade=t=in:d=0.008,afade=t=out:st={fade_start:.6f}:d={fade:.6f}[a{i}]"
        )
        if segment.overlap:
            offset = group_duration - segment.overlap
            parts.append(
                f"{video}[v{i}]xfade=transition=fade:duration={segment.overlap:.6f}"
                f":offset={offset:.6f}[xv{i}]"
            )
            parts.append(f"{audio}[a{i}]acrossfade=d={segment.overlap:.6f}[xa{i}]")
            video, audio = f"[xv{i}]", f"[xa{i}]"
            group_duration = offset + segment.duration
        else:
            if video:
                groups.append(video + audio)
            video, audio = f"[v{i}]", f"[a{i}]"
            group_duration = segment.duration
    groups.append(video + audio)
    parts.append(f"{''.join(groups)}concat=n={len(groups)}:v=1:a=1[cat][audio]")
    parts.append("[cat]subtitles=subtitle.ass[out]")

    voices = [cue for cue in cues if cue.voice is not None]
    if not voices:
        return ";".join(parts), "[audio]"

    labels: list[str] = []
    for offset, cue in enumerate(voices):
        source_index = insert_index + offset
        span = max(0.05, cue.end - cue.start)
        # 时间轴按实测时长排过，正常情况下语速≈1；只在被段长压缩时适度加速。
        rate = max(1.0, (cue.voice_duration or span) / span)
        if rate > 1.35:
            raise ComposeError(f"约 {cue.start:.1f} 秒处配音过长，请拆分台词或延长视频后再合成")
        # 同一集不同人物、旁白电平可能相差十余分贝。极短音节不足一个响度窗口。
        pitch = f"asetrate={round(48000 * cue.pitch)},aresample=48000," if cue.pitch != 1 else ""
        balance = (
            "loudnorm=I=-20:TP=-3:LRA=7,aresample=48000,"
            if (cue.voice_duration or span) >= 0.5
            else ""
        )
        parts.append(
            f"[{source_index}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=duration={(cue.voice_duration or span):.6f},{pitch}{balance}"
            f"atempo={rate / cue.pitch:.5f},"
            f"atrim=duration={span:.6f},asetpts=PTS-STARTPTS,"
            f"adelay={round(cue.start * 1000)}|{round(cue.start * 1000)}"
            f"[vo{offset}]"
        )
        labels.append(f"[vo{offset}]")
    parts.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0[voices]")
    parts.append(f"[audio]volume={settings.VOICEOVER_BED_VOLUME}[bed]")
    parts.append(
        f"[bed][voices]amix=inputs=2:duration=first:normalize=0,"
        f"volume={settings.VOICEOVER_GAIN},"
        "alimiter=limit=0.84:level=false:latency=true[mixed]"
    )
    return ";".join(parts), "[mixed]"


async def _render(
    target: Path, segments: list[Segment], cues: list[SubtitleCue], width: int, height: int
) -> MediaInfo:
    """在输出卷内编码并探测，通过后原子移动到正式路径。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix="compose-") as directory:
        workdir = Path(directory)
        pending = workdir / "render.mp4"
        (workdir / "subtitle.ass").write_text(build_ass(cues, width, height), encoding="utf-8")
        # 分镜较多时内联的滤镜图会超过 Windows 命令行长度限制，改用同目录脚本。
        graph, audio_label = _filter_graph(segments, cues, width, height, settings.COMPOSE_FPS)
        (workdir / "merge.ffgraph").write_text(graph, encoding="utf-8")
        args: list[str] = ["-xerror"]
        for segment in segments:
            args += ["-i", str(segment.path)]
        for segment in segments:
            if segment.insert:
                args += ["-i", str(segment.insert)]
        for cue in cues:
            if cue.voice is not None:
                args += ["-i", str(cue.voice)]
        args += [
            "-/filter_complex",
            "merge.ffgraph",
            "-map",
            "[out]",
            "-map",
            audio_label,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(pending),
        ]
        try:
            timeout = float(settings.COMPOSE_TIMEOUT_SECONDS)
            result = await run_ffmpeg_async(args, timeout=timeout, cwd=workdir)
            if not result.ok and "Unrecognized option '/filter_complex'" in result.stderr:
                # 老版 FFmpeg 通过独立参数读取滤镜脚本。
                args[args.index("-/filter_complex")] = "-filter_complex_script"
                result = await run_ffmpeg_async(args, timeout=timeout, cwd=workdir)
        except FfmpegMissingError as exc:
            raise ComposeError(str(exc)) from exc
        if not result.ok:
            logger.error("compose ffmpeg failed: %s", result.tail())
            raise ComposeError("合成失败，请检查片段编码、磁盘容量及 FFmpeg 日志")
        info = await probe_media(pending)
        if (info.width, info.height) != (width, height) or not info.duration or not info.has_audio:
            raise ComposeError("成片音视频校验失败，已保留上一个版本")
        expected = sum(segment.duration - segment.overlap for segment in segments)
        if abs(info.duration - expected) > max(0.08, 2 / settings.COMPOSE_FPS):
            raise ComposeError("成片时长与分镜时间轴不符，已保留上一个版本")
        pending.replace(target)
        return info


async def compose_episode(
    session: AsyncSession,
    episode_id: int,
    attempt: int = 0,
    *,
    job: VideoMerge | None = None,
    voiceover: bool = False,
    edit_plan: EditPlan | None = None,
) -> ComposeResult:
    """合成本集，兼容旧客户端的 attempt 参数，以服务端版本号区分每次导出。"""
    episode = await session.get(Episode, episode_id)
    if episode is None or episode.deleted_at is not None:
        raise ComposeError("分集不存在")
    drama = await session.get(Drama, episode.drama_id)
    if drama is None or drama.deleted_at is not None:
        raise ComposeError("剧集不存在")
    width, height = _canvas(drama.aspect_ratio, episode.resolution)
    script = episode.script_content or episode.content
    shots = await _source_shots(session, episode_id)
    review = await review_episode(session, episode)
    urls = [shot.url for shot in shots if shot.url]
    sources = await session.execute(select(Asset.url, Asset.details).where(Asset.url.in_(urls)))
    mock_urls = {
        url
        for url, details in sources
        if url and details and (details.get("provider") == "mock" or details.get("placeholder"))
    }
    # 转码可能持续数分钟，避免一直占用数据库连接。
    await session.commit()
    segments, missing = await _collect_segments(shots, mock_urls)
    if not segments:
        raise ComposeError("该集还没有已生成视频的分镜，请检查视频是否可播放及 FFmpeg 环境")

    # 先判断源视频是否短缺，剪辑师主动裁短、变速不应触发缺片警告。
    short_shots = tuple(s.number for s in segments if s.duration < s.planned * 0.8)
    if edit_plan:
        segments = await _apply_edits(session, segments, edit_plan, drama.id, episode_id)
        await session.commit()
    cues = build_cues(segments)
    if voiceover and cues:
        from app.services.voiceover import synthesize_line

        voice_files: list[Path | None] = []
        voice_durations: list[float] = []
        for cue in cues:
            try:
                path, duration, _voice = await synthesize_line(cue.text, cue.speaker)
            except Exception as exc:
                raise ComposeError(
                    f"第 {len(voice_files) + 1} 句配音失败，请检查语音服务后重试，已保留原成片"
                ) from exc
            voice_files.append(path)
            voice_durations.append(duration)
        cues = build_cues(segments, voice_durations=voice_durations, voice_files=voice_files)
    if edit_plan:
        cues = [replace(cue, pitch=edit_plan.pitch.get(cue.speaker, 1)) for cue in cues]
        cues = _add_captions(segments, cues)
    relative = f"generated/compose/{episode_id}-r{attempt}-{uuid4().hex}.mp4"
    output = storage_root() / relative
    info = await _render(output, segments, cues, width, height)
    result = ComposeResult(
        url=public_url(relative),
        relative=relative,
        duration=float(info.duration or 0.0),
        width=info.width,
        height=info.height,
        segments=len(segments),
        cues=len(cues),
        missing=missing,
        blockers=tuple(review.blockers),
        mock_storyboards=[s.number for s in segments if s.mock],
        voices=sum(cue.voice is not None for cue in cues),
        silent_shots=tuple(
            s.number for s in segments if not s.has_audio and not (voiceover and s.lines)
        ),
        short_shots=short_shots,
        dissolves=sum(s.overlap > 0 for s in segments),
        edit_plan=edit_plan,
        voiceover=voiceover,
    )
    try:
        await session.refresh(episode)
        await session.refresh(drama)
        if (
            episode.deleted_at is not None
            or drama.deleted_at is not None
            or _canvas(drama.aspect_ratio, episode.resolution) != (width, height)
            or (episode.script_content or episode.content) != script
            or shots != await _source_shots(session, episode_id)
        ):
            raise ComposeError("合成期间剧本、分镜或画幅已变更，请重新合成")
        _save_result(session, episode, result, info)
        if job is not None:
            job.status = "completed"
            job.merged_url = result.url
            job.duration = round(result.duration)
            job.completed_at = utcnow()
        await session.commit()
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return result


def _save_result(
    session: AsyncSession, episode: Episode, result: ComposeResult, info: MediaInfo
) -> None:
    """所有版本归档到资产表，预览结果不修改已发布的成片和状态。"""
    label = "预览" if result.preview else "成片"
    session.add(
        Asset(
            drama_id=episode.drama_id,
            episode_id=episode.id,
            name=f"{label} 第{episode.episode_number}集",
            description=f"{result.segments} 个分镜拼接",
            type="video",
            category="compose_preview" if result.preview else "compose",
            url=result.url,
            local_path=result.relative,
            file_size=(storage_root() / result.relative).stat().st_size,
            mime_type="video/mp4",
            width=info.width,
            height=info.height,
            duration=round(result.duration),
            format=info.format,
            details={
                "segments": result.segments,
                "cues": result.cues,
                "duration": result.duration,
                "missing_storyboards": result.missing,
                "blockers": result.blockers,
                "mock_storyboards": result.mock_storyboards,
                "voices": result.voices,
                "silent_shots": result.silent_shots,
                "short_shots": result.short_shots,
                "dissolves": result.dissolves,
                "edit_plan": result.edit_plan.model_dump(mode="json") if result.edit_plan else None,
                "voiceover": result.voiceover,
                "probe_tool": info.probe_tool,
            },
        )
    )
    if not result.preview:
        episode.video_url = result.url
        episode.status = "composed"
        episode.video_stale = False
        episode.duration = round(result.duration)


# 当前部署约束为单进程，入队检查和编码分别串行，排队时不占用数据库连接。
_submit_lock = asyncio.Lock()
_encoder = asyncio.Semaphore(1)


async def recover_interrupted_compositions() -> None:
    """重启后将本地未完成的转码标为失败，避免界面永久等待。"""
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(VideoMerge)
            .where(VideoMerge.provider == "ffmpeg", VideoMerge.status == "processing")
            .values(status="failed", error_msg="服务已重启，请重新合成", completed_at=utcnow())
        )
        await session.commit()


async def reserve_composition(session: AsyncSession, episode: Episode) -> tuple[VideoMerge, bool]:
    """同集重复请求复用现有记录，返回任务与是否需要启动编码。"""
    async with _submit_lock:
        existing = await session.scalar(
            select(VideoMerge).where(
                VideoMerge.episode_id == episode.id,
                VideoMerge.provider == "ffmpeg",
                VideoMerge.status == "processing",
                VideoMerge.deleted_at.is_(None),
            )
        )
        if existing:
            return existing, False
        job = VideoMerge(
            episode_id=episode.id, drama_id=episode.drama_id, provider="ffmpeg", status="processing"
        )
        session.add(job)
        await session.commit()
        return job, True


async def run_composition(
    factory: async_sessionmaker[AsyncSession],
    job_id: int,
    *,
    voiceover: bool = False,
    edit_plan: EditPlan | None = None,
) -> ComposeResult | None:
    """在独立会话中执行本地转码，错误落库供前端轮询。"""
    async with _encoder, factory() as session:
        job = await session.get(VideoMerge, job_id)
        if job is None or job.episode_id is None or job.status != "processing":
            return None
        try:
            return await compose_episode(
                session, job.episode_id, job=job, voiceover=voiceover, edit_plan=edit_plan
            )
        except Exception as exc:
            await session.rollback()
            logger.exception("compose job %s failed", job_id)
            message = str(exc) if isinstance(exc, ComposeError) else "合成出错，请检查服务日志"
            await session.execute(
                update(VideoMerge)
                .where(VideoMerge.id == job_id)
                .values(status="failed", error_msg=message, completed_at=utcnow())
            )
            await session.commit()
            return None
