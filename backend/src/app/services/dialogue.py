"""分镜对白与子镜头时间码，供审片和合成使用。"""

import re
from dataclasses import dataclass

SHOT_RE = re.compile(r"【镜头\s*\d+】")
RANGE_RE = re.compile(r"(?m)^\s*(\d+(?:\.\d+)?)\s*[秒s]?\s*[-~至–—]\s*(\d+(?:\.\d+)?)\s*[秒s]")
_DIALOGUE = r'(?P<who>[\w·-]{1,24})\s*说\s*[：:]\s*[「『“"](?P<text>[^」』”"\n【]+)[」』”"]'
_SPEECH_RE = re.compile(
    _DIALOGUE
    + r"|旁白\s*[：:]\s*(?P<narration>[^\n【]+?)(?=$|\n|【|旁白\s*[：:]|"
    + r'[\w·-]{1,24}\s*说\s*[：:]\s*[「『“"])'
)


@dataclass(frozen=True)
class SpokenLine:
    """一句可字幕化、可配音的台词。"""

    text: str
    speaker: str = ""
    position: float = 0.0


def extract_spoken(description: str, video_prompt: str = "") -> list[SpokenLine]:
    """按出现顺序抽出台词与旁白，保留说话人用于选配音音色。"""
    description = description or ""
    markers = list(SHOT_RE.finditer(description))
    ranges = [(float(a), float(b)) for a, b in RANGE_RE.findall(video_prompt)]
    # 时间码须从 0 连续覆盖每个子镜头。旧提示或时间码有误时等分素材。
    timed = (
        bool(markers)
        and len(ranges) == len(markers)
        and ranges[0][0] == 0
        and all(0 <= a < b <= 3600 for a, b in ranges)
        and all(left[1] == right[0] for left, right in zip(ranges, ranges[1:], strict=False))
    )
    lines: list[SpokenLine] = []
    for match in _SPEECH_RE.finditer(description):
        text = (match["text"] or match["narration"]).strip()
        if not text:
            continue
        # 将计划时间换成比例，合成时再映射到实测片长。
        index = sum(marker.start() < match.start() for marker in markers) - 1
        position = max(0, index) / max(1, len(markers))
        if timed and index >= 0:
            position = ranges[index][0] / ranges[-1][1]
        lines.append(SpokenLine(text, match["who"] or "旁白", position))
    return lines


def relative_timecodes(prompt: str, offset: int, duration: int) -> str:
    """仅当完整连续地覆盖该镜在全片中的区间时，转成分镜本地时间。"""
    if offset <= 0 or duration <= 0:
        return prompt
    spans = [(float(a), float(b)) for a, b in RANGE_RE.findall(prompt)]
    if (
        not spans or spans[0][0] != offset or spans[-1][1] != offset + duration
        or any(a >= b for a, b in spans)
        or any(a[1] != b[0] for a, b in zip(spans, spans[1:], strict=False))
    ):
        return prompt

    def local(m: re.Match[str]) -> str:
        prefix = m.group(0)[:m.start(1) - m.start()]
        a, b = (round(float(n) - offset, 6) for n in m.groups())
        return f"{prefix}{a:g}-{b:g}秒"

    return RANGE_RE.sub(local, prompt)
