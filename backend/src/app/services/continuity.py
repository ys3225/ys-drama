"""剧本场号与拍摄地点独立。确定性检查用于发布，文字推断仅供审片。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Character, Prop, Storyboard, StoryboardCharacter, StoryboardProp
from app.models.drama import Episode
from app.models.task import Asset, SysTask
from app.services.dialogue import RANGE_RE, SHOT_RE, extract_spoken

_HEADER = re.compile(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?S(\d{1,5})(?=[ \t|｜:：]|$)")


def script_scenes(script: str) -> list[int]:
    return [int(n) for n in _HEADER.findall(script)]


@dataclass
class Review:
    scenes: list[int]
    seconds: int = 0
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    shot_issues: dict[int, list[str]] = field(default_factory=dict)

    def flag(self, shot: Storyboard, group: list[str], message: str) -> None:
        group.append(message)
        if shot.id is not None:
            self.shot_issues.setdefault(shot.id, []).append(message)


def check_sequence(script: str, boards: list[Storyboard], *, generated: bool = False) -> Review:
    expected = script_scenes(script)
    review = Review(expected, sum(b.duration or 0 for b in boards))
    # 同一地点可以对应多个剧本场号。逐字引用另一场的长句时提示错场。
    headers = list(_HEADER.finditer(script))
    passages = [
        (
            int(m[1]),
            re.sub(
                r"\s+",
                "",
                script[m.end() : headers[i + 1].start() if i + 1 < len(headers) else len(script)],
            ),
        )
        for i, m in enumerate(headers)
    ]
    seen: dict[str, int] = {}
    mapped: list[int] = []
    for index, b in enumerate(boards, start=1):
        n = b.storyboard_number
        if index > 1 and n == boards[index - 2].storyboard_number:
            review.flag(b, review.blockers, f"第 {n} 镜编号重复")
        elif n != (boards[index - 2].storyboard_number + 1 if index > 1 else 1):
            review.flag(b, review.warnings, f"第 {n} 镜前编号不连续，请核对删镜")
        if b.video_url:
            if b.status in ("needs_frame", "needs_video"):
                review.flag(b, review.blockers, f"第 {n} 镜已更改，视频仍为旧版，请重新生成")
            if b.video_url in seen:
                review.flag(b, review.blockers, f"第 {n} 镜与第 {seen[b.video_url]} 镜使用同一视频")
            seen[b.video_url] = n
        if b.script_scene is not None and (not mapped or mapped[-1] != b.script_scene):
            mapped.append(b.script_scene)
        prompt = b.video_prompt or ""
        desc = b.description or ""
        if len(passages) > 1 and b.script_scene is not None:
            clean = re.sub(r"【[^】]*】|\s+", "", desc)
            for sentence in re.split(r"[。！？!?]", clean):
                if len(sentence) < 12:
                    continue
                matches = {scene for scene, body in passages if sentence in body}
                if len(matches) == 1 and b.script_scene not in matches:
                    issues = review.blockers if generated else review.warnings
                    review.flag(b, issues, f"第 {n} 镜原句来自 S{matches.pop():02}，请复核剧本场号")
                    break
        times = [(float(a), float(z)) for a, z in RANGE_RE.findall(prompt)]
        markers = SHOT_RE.findall(desc)
        lines = extract_spoken(desc, prompt)
        if b.duration and sum(len(line.text) for line in lines) > b.duration * 4.5:
            review.flag(b, review.warnings, f"第 {n} 镜对白过密，建议拆分或延长")
        if generated and (
            not prompt.strip() or not desc.strip() or not b.duration or b.duration < 1
        ):
            review.flag(b, review.blockers, f"第 {n} 镜缺少画面描述、提示词或有效时长")
        if times and (
            times[0][0] != 0
            or times[-1][1] != b.duration
            or any(a >= z for a, z in times)
            or any(left[1] != right[0] for left, right in zip(times, times[1:], strict=False))
            or (markers and len(markers) != len(times))
        ):
            issues = review.blockers if generated else review.warnings
            review.flag(b, issues, f"第 {n} 镜时间码和子镜头数量或时长不符")
        if len(markers) > 2 or (len(markers) > 1 and (b.duration or 0) <= 5):
            review.flag(b, review.warnings, f"第 {n} 镜切换过密，建议拆开动作")
        if (
            index > 1
            and prompt.strip()
            and prompt.strip() == (boards[index - 2].video_prompt or "").strip()
        ):
            review.flag(b, review.warnings, f"第 {n} 镜与上一镜提示词重复")
    if expected:
        if not generated and not mapped:
            review.blockers.append("尚未核对剧本场次，请在分镜编辑中逐镜填写剧本场号")
        elif mapped != expected or any(b.script_scene is None for b in boards):
            missing = [f"S{s:02}" for s in expected if s not in mapped]
            review.blockers.append(
                "剧本缺场 " + "、".join(missing)
                if missing
                else "分镜场号缺失或顺序与剧本不符，请按原剧本逐镜校对"
            )
    return review


async def review_episode(
    session: AsyncSession, episode: Episode, *, generated: bool = False
) -> Review:
    boards = list(
        await session.scalars(
            select(Storyboard)
            .where(Storyboard.episode_id == episode.id, Storyboard.deleted_at.is_(None))
            .order_by(Storyboard.storyboard_number, Storyboard.id)
            .execution_options(populate_existing=True)
        )
    )
    script = episode.script_content or episode.content or ""
    review = check_sequence(script, boards, generated=generated)
    if not boards:
        review.blockers.append("没有可用分镜")
        return review
    ids = [b.id for b in boards]
    characters = list(
        await session.scalars(
            select(Character).where(
                Character.drama_id == episode.drama_id, Character.deleted_at.is_(None)
            )
        )
    )
    props = list(
        await session.scalars(
            select(Prop).where(Prop.drama_id == episode.drama_id, Prop.deleted_at.is_(None))
        )
    )
    cast = {
        (link.storyboard_id, link.character_id)
        for link in await session.scalars(
            select(StoryboardCharacter).where(StoryboardCharacter.storyboard_id.in_(ids))
        )
    }
    items = {
        (link.storyboard_id, link.prop_id)
        for link in await session.scalars(
            select(StoryboardProp).where(StoryboardProp.storyboard_id.in_(ids))
        )
    }
    # 只比较有明确生成记录的视频。历史素材和外部导入不假定来源。
    takes = {
        url: (prompt, params or {})
        for url, prompt, params in await session.execute(
            select(Asset.url, SysTask.prompt, SysTask.params)
            .join(SysTask, Asset.video_gen_id == SysTask.id)
            .where(
                Asset.drama_id == episode.drama_id,
                Asset.url.in_([b.video_url for b in boards if b.video_url]),
            )
        )
    }
    frames = {
        url: aid
        for url, aid in await session.execute(
            select(Asset.url, Asset.id).where(
                Asset.drama_id == episode.drama_id,
                Asset.type == "image",
                Asset.url.in_([b.composed_image for b in boards if b.composed_image]),
                Asset.deleted_at.is_(None),
            )
        )
    }
    speakers = {line.speaker for b in boards for line in extract_spoken(b.description or "")}
    if review.scenes:
        absent = [
            c.name
            for c in characters
            if c.name
            and len(c.name) >= 2
            and re.search(r"(?m)^\s*" + re.escape(c.name) + r"\s*[：:]", script)
            and c.name not in speakers
        ]
        if absent:
            issues = review.blockers if generated else review.warnings
            issues.append("分镜未识别到这些角色的剧本对白，请核对 " + "、".join(absent))
    if not props and not items:
        review.warnings.append("暂无道具资产，请检查反复出现的物件、食物与交接物")
    hashes: dict[str, int] = {}
    checksums = {
        url: (details or {}).get("checksum_sha256")
        for url, details in await session.execute(
            select(Asset.url, Asset.details).where(
                Asset.drama_id == episode.drama_id,
                Asset.type == "video",
                Asset.url.in_([b.video_url for b in boards if b.video_url]),
            )
        )
    }
    for b in boards:
        n = b.storyboard_number
        checksum = checksums.get(b.video_url)
        if checksum:
            earlier = hashes.setdefault(checksum, n)
            if earlier != n:
                review.flag(b, review.blockers, f"第 {n} 镜与第 {earlier} 镜视频文件内容相同")
        text = "\n".join([b.description or "", b.image_prompt or "", b.video_prompt or ""])
        for entities, links, label in ((characters, cast, "角色"), (props, items, "道具")):
            missing = [
                e.name
                for e in entities
                if e.name and len(e.name) >= 2 and e.name in text and (b.id, e.id) not in links
            ]
            if missing:
                review.flag(
                    b,
                    review.warnings,
                    f"第 {n} 镜提及未绑定{label} {'、'.join(missing)}，请确认是否入画",
                )
        if not b.scene_id:
            review.flag(b, review.warnings, f"第 {n} 镜未绑定场景")
        if b.video_url and b.video_url in takes:
            prompt, params = takes[b.video_url]
            if prompt and b.video_prompt and prompt.strip() != b.video_prompt.strip():
                review.flag(b, review.warnings, f"第 {n} 镜视频与当前提示词不同，请核对版本")
            first = params.get("first_frame_asset_id")
            if first and b.composed_image in frames and frames[b.composed_image] != first:
                review.flag(b, review.warnings, f"第 {n} 镜视频使用的首帧与当前分镜图不同")
    return review
