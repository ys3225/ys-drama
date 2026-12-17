"""字幕配音：按字幕文本生成中文语音，并用真实时长驱动字幕时间轴。

配音不是「给成片随便铺一条音轨」：每条字幕都要在同一时刻开始、同一时刻结束，
所以这里返回音频文件的探测时长，由 compose.build_cues 重新排时间轴。

为了让角色听起来像「人」而不是「机器念稿」，每个角色有专属音色与韵律
（语速/音高/音量），并按标点做轻度情感起伏。缓存键包含全部韵律参数，
改配置后不会命中旧音频。

音频文件按「文本 + 音色 + 韵律」哈希缓存，重复合成不会再次调用 TTS。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

import edge_tts

from app.config import settings
from app.core.logging import logger
from app.core.paths import storage_root
from app.services.media_probe import probe_media


@dataclass(frozen=True)
class Prosody:
    """一句台词的韵律参数，直接传给 edge-tts。"""

    rate: str
    pitch: str
    volume: str


_PERCENT = re.compile(r"^([+-]?\d+)%$")
_HERTZ = re.compile(r"^([+-]?\d+)Hz$")


def _shift_offset(value: str, delta: int, *, unit: str) -> str:
    """把 '+8%' / '-12Hz' 这类偏移加上一个增量，保持字符串格式。"""
    pattern = _PERCENT if unit == "%" else _HERTZ
    match = pattern.match(value.strip())
    base = int(match.group(1)) if match else 0
    return f"{base + delta:+d}{unit}"


def prosody_for(text: str, speaker: str = "") -> Prosody:
    """按角色取韵律，再按台词标点做轻度情感调整。

    - 感叹句：略提语速与音量，语气更果断有力；
    - 疑问句：句尾音高上扬，避免陈述式念读；
    - 省略号 / 破折号：放慢，留出迟疑感。
    """
    name = speaker.strip()
    custom = settings.VOICEOVER_PROSODY.get(name, {})
    rate = custom.get("rate", settings.VOICEOVER_RATE)
    pitch = custom.get("pitch", "+0Hz")
    volume = custom.get("volume", "+0%")

    if settings.VOICEOVER_EMOTION:
        if "？" in text or "!" in text or "！" in text:
            rate = _shift_offset(rate, 6, unit="%")
            volume = _shift_offset(volume, 8, unit="%")
            pitch = _shift_offset(pitch, 6, unit="Hz")
        elif "?" in text:
            pitch = _shift_offset(pitch, 10, unit="Hz")
        if "…" in text or "—" in text:
            rate = _shift_offset(rate, -12, unit="%")

    return Prosody(rate=rate, pitch=pitch, volume=volume)


def voice_for(speaker: str) -> str:
    """旁白与角色对白使用不同音色，主要角色各有专属声线。"""
    if speaker.strip() == "旁白":
        return settings.VOICEOVER_NARRATION_VOICE
    return settings.VOICEOVER_SPEAKERS.get(speaker.strip()) or settings.VOICEOVER_VOICE


def _cache_path(text: str, voice: str, prosody: Prosody) -> Path:
    digest = hashlib.sha1(
        f"{text}|{voice}|{prosody.rate}|{prosody.pitch}|{prosody.volume}".encode()
    ).hexdigest()[:20]
    return storage_root() / "generated" / "voiceover" / f"{digest}.mp3"


async def synthesize_line(text: str, speaker: str = "") -> tuple[Path, float, str]:
    """合成一句台词，返回（本地文件, 实际时长秒, 音色）。"""
    voice = voice_for(speaker)
    prosody = prosody_for(text, speaker)
    target = _cache_path(text, voice, prosody)
    target.parent.mkdir(parents=True, exist_ok=True)

    if target.is_file():
        info = await probe_media(target)
        if info.duration and info.duration > 0.2:
            return target, float(info.duration), voice

    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    last_error: Exception | None = None
    # 直连优先：本机网络可直连微软 TTS，而 HTTPS_PROXY(127.0.0.1:65124) 对
    # speech.platform.bing.com 的 wss 握手会 ConnectionReset，反而不通。
    # 直连失败后再退回代理兜底，两者都不行才报错。
    for use_proxy, backoff in (
        (False, 0),
        (True, 0),
        (True, 1),
        (False, 2),
        (False, 3),
    ):
        try:
            communicate = edge_tts.Communicate(
                text,
                voice,
                rate=prosody.rate,
                pitch=prosody.pitch,
                volume=prosody.volume,
                proxy=proxy if use_proxy else None,
            )
            await communicate.save(str(target))
            info = await probe_media(target)
            if info.duration and info.duration > 0.2:
                return target, float(info.duration), voice
            raise RuntimeError("配音文件探测不到有效时长")
        except Exception as exc:  # edge-tts 的异常类型不稳定，统一重试
            last_error = exc
            target.unlink(missing_ok=True)
            if backoff:
                await asyncio.sleep(backoff)
    logger.warning("voiceover failed for %r: %s", text[:20], last_error)
    raise RuntimeError(f"配音合成失败：{text[:20]}") from last_error
