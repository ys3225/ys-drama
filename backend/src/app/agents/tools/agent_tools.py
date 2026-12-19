"""剧本改写 + 资产提取两个 Agent 所需的工具实现。

工具名必须与 workspace 提示词、tool_registry.py 里的 19 个名字逐字一致。
去重规则（来自 extractor.md / SKILL.md）：
    - 角色/道具：按归一化名字（去括号及其后内容）精确匹配，同名复用
    - 场景：按【归一化地点 + 时间段】精确匹配
关联：保存后自动写入 episode_characters / episode_scenes / episode_props。
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import (
    Character,
    CharacterStyling,
    EpisodeCharacter,
    EpisodeProp,
    EpisodeScene,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.base import utcnow
from app.models.config import StylePreset
from app.models.drama import Drama, Episode
from app.repositories.asset import CharacterRepository, PropRepository, SceneRepository
from app.services.continuity import script_scenes
from app.services.script_versions import save_script_version
from app.services.storyboard_versions import archive_storyboards

_BRACKET_RE = re.compile(r"[（(].*$")

# update_storyboard 允许直接覆盖的文本字段（白名单，避免模型改到 status/url 等）
_STORYBOARD_TEXT_FIELDS: tuple[str, ...] = (
    "title",
    "location",
    "time",
    "shot_type",
    "angle",
    "movement",
    "description",
    "result",
    "atmosphere",
    "image_prompt",
    "video_prompt",
    "bgm_prompt",
    "sound_effect",
)


def _as_int(value: object) -> int | None:
    """把模型可能传成字符串的 id/数字转成 int；无效返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None


def _as_id_list(value: object) -> list[int]:
    """把 id 数组容错成 int 列表（忽略无法解析的元素）。"""
    if not isinstance(value, list):
        return []
    out: list[int] = []
    for item in value:
        parsed = _as_int(item)
        if parsed is not None:
            out.append(parsed)
    return out


def normalize_name(raw: str) -> str:
    """归一化名字：去掉括号及之后的内容、首尾空白，用于去重比较。"""
    return _BRACKET_RE.sub("", raw or "").strip()


def normalize_location(raw: str) -> str:
    """归一化地点：去空白、转小写。"""
    return re.sub(r"\s+", "", raw or "").lower()


class AgentTools:
    """一次 Agent 运行的工具集合，绑定到具体 session 与剧集上下文。"""

    def __init__(
        self,
        session: AsyncSession,
        episode_id: int,
        drama_id: int,
        *,
        agent_type: str = "",
    ) -> None:
        self.session = session
        self.episode_id = episode_id
        self.drama_id = drama_id
        self.agent_type = agent_type

    # ---- 读工具 ----
    async def read_episode_script(self, args: dict[str, Any]) -> str:
        """读取分集的小说原文（content），供剧本改写使用。"""
        del args
        ep = await self.session.get(Episode, self.episode_id)
        if ep is None:
            return "错误：分集不存在"
        return ep.content or ""

    async def read_script_for_extraction(self, args: dict[str, Any]) -> str:
        """读取分集的格式化剧本（script_content），供资产提取使用。"""
        del args
        ep = await self.session.get(Episode, self.episode_id)
        if ep is None:
            return "错误：分集不存在"
        content = ep.script_content or ep.content or ""
        if not content:
            return "错误：该分集还没有剧本，请先完成剧本改写"
        return content

    async def read_existing_characters(self, args: dict[str, Any]) -> str:
        del args
        chars = await CharacterRepository(self.session).list(drama_id=self.drama_id, limit=500)
        linked = set(
            (
                await self.session.execute(
                    select(EpisodeCharacter.character_id).where(
                        EpisodeCharacter.episode_id == self.episode_id
                    )
                )
            )
            .scalars()
            .all()
        )
        items = [
            {
                "id": c.id,
                "name": c.name,
                "normalized_name": normalize_name(c.name),
                "appearance": c.appearance,
                "styling": c.styling,
                "linked_to_episode": c.id in linked,
            }
            for c in chars
        ]
        return json.dumps(items, ensure_ascii=False)

    async def read_existing_scenes(self, args: dict[str, Any]) -> str:
        del args
        scenes = await SceneRepository(self.session).list(drama_id=self.drama_id, limit=500)
        linked = set(
            (
                await self.session.execute(
                    select(EpisodeScene.scene_id).where(EpisodeScene.episode_id == self.episode_id)
                )
            )
            .scalars()
            .all()
        )
        items = [
            {
                "id": s.id,
                "location": s.location,
                "normalized_location": normalize_location(s.location),
                "time": s.time,
                "lighting": s.lighting,
                "linked_to_episode": s.id in linked,
            }
            for s in scenes
        ]
        return json.dumps(items, ensure_ascii=False)

    async def read_existing_props(self, args: dict[str, Any]) -> str:
        del args
        props = await PropRepository(self.session).list(drama_id=self.drama_id, limit=500)
        linked = set(
            (
                await self.session.execute(
                    select(EpisodeProp.prop_id).where(EpisodeProp.episode_id == self.episode_id)
                )
            )
            .scalars()
            .all()
        )
        items = [
            {
                "id": p.id,
                "name": p.name,
                "normalized_name": normalize_name(p.name),
                "type": p.type,
                "linked_to_episode": p.id in linked,
            }
            for p in props
        ]
        return json.dumps(items, ensure_ascii=False)

    # ---- 写工具 ----
    async def save_script(self, args: dict[str, Any]) -> str:
        """保存改写后的完整剧本到 script_content。"""
        content = str(args.get("content") or "")
        if not content:
            content = str(args.get("script_content") or "")
        ep = await self.session.get(Episode, self.episode_id)
        if ep is None:
            return "错误：分集不存在"
        await save_script_version(self.session, ep, content)
        return f"剧本已保存，共 {len(content)} 字"

    async def save_dedup_characters(self, args: dict[str, Any]) -> str:
        """去重保存角色并关联到当前集。参数：characters 数组。"""
        payload = self._extract_list(args, "characters")
        repo = CharacterRepository(self.session)
        existing = await repo.list(drama_id=self.drama_id, limit=1000)
        by_name = {normalize_name(c.name): c for c in existing}
        created, updated = 0, 0
        for item in payload:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            key = normalize_name(name)
            found = by_name.get(key)
            if found is None:
                found = Character(
                    drama_id=self.drama_id,
                    name=name,
                    role=item.get("role"),
                    description=item.get("description"),
                    appearance=item.get("appearance"),
                    styling=item.get("styling"),
                    personality=item.get("personality"),
                )
                await repo.add(found)
                by_name[key] = found
                created += 1
            else:
                # 合并：只补空字段，不覆盖已有内容
                for field in ("role", "description", "appearance", "styling", "personality"):
                    if not getattr(found, field) and item.get(field):
                        setattr(found, field, item[field])
                updated += 1

            # 多造型卡
            for styling in item.get("stylings") or []:
                if not isinstance(styling, dict):
                    continue
                s_name = str(styling.get("name") or "").strip()
                if not s_name:
                    continue
                dup = await self.session.scalar(
                    select(CharacterStyling).where(
                        CharacterStyling.character_id == found.id,
                        CharacterStyling.name == s_name,
                        CharacterStyling.deleted_at.is_(None),
                    )
                )
                if dup is None:
                    self.session.add(
                        CharacterStyling(
                            drama_id=self.drama_id,
                            character_id=found.id,
                            name=s_name,
                            styling=styling.get("styling"),
                        )
                    )

            await self._link(EpisodeCharacter, "character_id", found.id)

        await self.session.flush()
        return f"角色保存完成：新增 {created}，复用/更新 {updated}"

    async def save_dedup_scenes(self, args: dict[str, Any]) -> str:
        """去重保存场景并关联到当前集。参数：scenes 数组。"""
        payload = self._extract_list(args, "scenes")
        repo = SceneRepository(self.session)
        existing = await repo.list(drama_id=self.drama_id, limit=1000)
        by_key = {(normalize_location(s.location), s.time): s for s in existing}
        created, updated = 0, 0
        for item in payload:
            location = str(item.get("location") or "").strip()
            time = str(item.get("time") or "").strip() or "白天"
            if not location:
                continue
            key = (normalize_location(location), time)
            found = by_key.get(key)
            if found is None:
                found = Scene(
                    drama_id=self.drama_id,
                    episode_id=self.episode_id,
                    location=location,
                    time=time,
                    prompt=str(item.get("prompt") or ""),
                    lighting=item.get("lighting"),
                )
                await repo.add(found)
                by_key[key] = found
                created += 1
            else:
                for field in ("prompt", "lighting"):
                    if not getattr(found, field) and item.get(field):
                        setattr(found, field, item[field])
                updated += 1
            await self._link(EpisodeScene, "scene_id", found.id)

        await self.session.flush()
        return f"场景保存完成：新增 {created}，复用/更新 {updated}"

    async def save_dedup_props(self, args: dict[str, Any]) -> str:
        """去重保存道具并关联到当前集。参数：props 数组（可为空）。"""
        payload = self._extract_list(args, "props")
        repo = PropRepository(self.session)
        existing = await repo.list(drama_id=self.drama_id, limit=1000)
        by_name = {normalize_name(p.name): p for p in existing}
        created, updated = 0, 0
        for item in payload:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            key = normalize_name(name)
            found = by_name.get(key)
            if found is None:
                found = Prop(
                    drama_id=self.drama_id,
                    name=name,
                    type=item.get("type"),
                    description=item.get("description"),
                    prompt=item.get("description"),
                )
                await repo.add(found)
                by_name[key] = found
                created += 1
            else:
                for field in ("type", "description"):
                    if not getattr(found, field) and item.get(field):
                        setattr(found, field, item[field])
                updated += 1
            await self._link(EpisodeProp, "prop_id", found.id)

        await self.session.flush()
        return f"道具保存完成：新增 {created}，复用/更新 {updated}"

    # ---- 分镜工具（storyboard_breaker）----
    async def read_storyboard_context(self, args: dict[str, Any]) -> str:
        """读取分镜拆解所需的全部上下文：剧本、角色（含造型卡）、场景、道具、已有分镜。"""
        del args
        ep = await self.session.get(Episode, self.episode_id)
        if ep is None:
            return "错误：分集不存在"
        script = ep.script_content or ep.content or ""
        if not script.strip():
            return "错误：该分集还没有剧本，请先完成剧本改写或资产提取"

        chars = await CharacterRepository(self.session).list(drama_id=self.drama_id, limit=500)
        # 优先使用本集提取的资产，兼容没有分集关联的手动建档和旧项目。
        character_ids = set(await self.session.scalars(
            select(EpisodeCharacter.character_id).where(EpisodeCharacter.episode_id == ep.id)
        ))
        chars = [c for c in chars if c.id in character_ids] or chars
        stylings = (
            list(
                (
                    await self.session.execute(
                        select(CharacterStyling).where(
                            CharacterStyling.character_id.in_([c.id for c in chars]),
                            CharacterStyling.deleted_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            if chars
            else []
        )
        styling_by_char: dict[int, list[dict[str, Any]]] = {}
        for s in stylings:
            styling_by_char.setdefault(s.character_id, []).append(
                {"styling_id": s.id, "name": s.name, "styling": s.styling}
            )

        scenes = await SceneRepository(self.session).list(drama_id=self.drama_id, limit=500)
        props = await PropRepository(self.session).list(drama_id=self.drama_id, limit=1000)
        scene_ids = set(await self.session.scalars(
            select(EpisodeScene.scene_id).where(EpisodeScene.episode_id == ep.id)
        ))
        prop_ids = set(await self.session.scalars(
            select(EpisodeProp.prop_id).where(EpisodeProp.episode_id == ep.id)
        ))
        scenes = [s for s in scenes if s.id in scene_ids or s.episode_id == ep.id] or scenes
        props = [p for p in props if p.id in prop_ids] or props
        existing = list(
            (
                await self.session.execute(
                    select(Storyboard)
                    .where(
                        Storyboard.episode_id == self.episode_id,
                        Storyboard.deleted_at.is_(None),
                    )
                    .order_by(Storyboard.storyboard_number)
                )
            )
            .scalars()
            .all()
        )

        existing_payload: list[dict[str, Any]] = []
        for board in existing:
            item: dict[str, Any] = {
                "storyboard_id": board.id,
                "shot_number": board.storyboard_number,
                "title": board.title,
                "duration": board.duration,
            }
            if self.agent_type == "prompt_generator":
                item.update(
                    {
                        "description": board.description,
                        "result": board.result,
                        "atmosphere": board.atmosphere,
                        "image_prompt": board.image_prompt,
                        "video_prompt": board.video_prompt,
                        "scene_id": board.scene_id,
                        "location": board.location,
                        "time": board.time,
                        "character_ids": list(
                            await self.session.scalars(
                                select(StoryboardCharacter.character_id).where(
                                    StoryboardCharacter.storyboard_id == board.id
                                )
                            )
                        ),
                        "prop_ids": list(
                            await self.session.scalars(
                                select(StoryboardProp.prop_id).where(
                                    StoryboardProp.storyboard_id == board.id
                                )
                            )
                        ),
                    }
                )
            existing_payload.append(item)

        payload = {
            "script": script,
            "script_scenes": script_scenes(script),
            "characters": [
                {
                    "id": c.id,
                    "name": c.name,
                    "role": c.role,
                    "appearance": c.appearance or c.final_prompt,
                    "styling": c.styling,
                    "stylings": styling_by_char.get(c.id, []),
                }
                for c in chars
            ],
            "scenes": [
                {
                    "id": s.id,
                    "location": s.location,
                    "time": s.time,
                    "prompt": s.prompt,
                    "lighting": s.lighting,
                }
                for s in scenes
            ],
            "props": [
                {"id": p.id, "name": p.name, "type": p.type, "description": p.description}
                for p in props
            ],
            "existing_storyboards": existing_payload,
        }
        return json.dumps(payload, ensure_ascii=False)

    async def save_storyboards(self, args: dict[str, Any]) -> str:
        """批量保存分镜段落；replace_existing=true 时先归档该集旧分镜。

        提示词里字段名叫 shot_number，模型列是 storyboard_number，这里做映射。
        角色/道具关联写入 storyboards 的关联表，供后续生视频挂参考图。
        """
        items = self._extract_list(args, "storyboards")
        if not items:
            return "错误：storyboards 为空，没有可保存的分镜"
        if args.get("replace_existing") is True:
            await archive_storyboards(
                self.session, self.episode_id, self.drama_id, "重新拆分镜前自动备份"
            )

        # 只补全明确的 @引用，不因台词提及或同名子串添加画外人物。
        known: dict[str, tuple[str, int] | None] = {}
        for model, key in ((Character, "character_ids"), (Prop, "prop_ids")):
            rows = await self.session.execute(select(model.name, model.id).where(
                model.drama_id == self.drama_id, model.deleted_at.is_(None)
            ))
            for name, entity_id in rows:
                if name:
                    known[name] = (key, entity_id) if name not in known else None
        pattern = "|".join(re.escape(name) for name in sorted(known, key=len, reverse=True))
        mentions = re.compile(f"@({pattern})") if pattern else None
        created = 0
        for item in items:
            if mentions:
                for name in mentions.findall(str(item.get("video_prompt") or "")):
                    target = known.get(name)
                    if target:
                        key, entity_id = target
                        item[key] = [*_as_id_list(item.get(key)), entity_id]
            number = _as_int(item.get("shot_number") or item.get("storyboard_number"))
            if number is None:
                number = await self._next_storyboard_number()
            board = Storyboard(
                episode_id=self.episode_id,
                storyboard_number=number,
                script_scene=_as_int(item.get("script_scene")),
                scene_id=await self._scene_id(item.get("scene_id")),
                title=item.get("title"),
                location=item.get("location"),
                time=item.get("time"),
                shot_type=item.get("shot_type"),
                angle=item.get("angle"),
                movement=item.get("movement"),
                description=item.get("description"),
                result=item.get("result"),
                atmosphere=item.get("atmosphere"),
                image_prompt=item.get("image_prompt"),
                video_prompt=item.get("video_prompt"),
                bgm_prompt=item.get("bgm_prompt"),
                sound_effect=item.get("sound_effect"),
                duration=_as_int(item.get("duration")) or 0,
                status="pending",
            )
            self.session.add(board)
            await self.session.flush()
            created += 1
            await self._bind_storyboard_assets(board, item)

        await self.session.flush()
        total = await self.session.scalar(
            select(func.count())
            .select_from(Storyboard)
            .where(
                Storyboard.episode_id == self.episode_id,
                Storyboard.deleted_at.is_(None),
            )
        )
        return f"分镜保存完成：本次写入 {created} 个段落，该集现有 {total} 个"

    async def update_storyboard(self, args: dict[str, Any]) -> str:
        """更新单个分镜的指定字段（未提供的字段保持原值）。"""
        board_id = _as_int(args.get("storyboard_id"))
        if board_id is None:
            number = _as_int(args.get("shot_number") or args.get("storyboard_number"))
            if number is None:
                return "错误：需要提供 storyboard_id 或 shot_number"
            board_id = await self.session.scalar(
                select(Storyboard.id).where(
                    Storyboard.episode_id == self.episode_id,
                    Storyboard.storyboard_number == number,
                    Storyboard.deleted_at.is_(None),
                )
            )
            if board_id is None:
                return f"错误：第 {number} 个分镜不存在"

        board = await self.session.scalar(
            update(Storyboard)
            .where(
                Storyboard.id == board_id,
                Storyboard.episode_id == self.episode_id,
                Storyboard.deleted_at.is_(None),
            )
            .values(updated_at=utcnow())
            .returning(Storyboard)
        )
        if board is None:
            return "错误：分镜不存在或不属于当前分集"

        changed: list[str] = []
        for field in _STORYBOARD_TEXT_FIELDS:
            if field in args and args[field] is not None:
                setattr(board, field, args[field])
                changed.append(field)
        if "duration" in args and args["duration"] is not None:
            board.duration = _as_int(args["duration"]) or board.duration
            changed.append("duration")
        if "script_scene" in args:
            board.script_scene = _as_int(args["script_scene"])
            changed.append("script_scene")
        if "scene_id" in args:
            board.scene_id = await self._scene_id(args["scene_id"])
            changed.append("scene_id")
        if any(k in args for k in ("character_ids", "character_stylings", "prop_ids")):
            await self._bind_storyboard_assets(board, args, replace=True)
            changed.append("关联")
        await self.session.flush()
        return f"分镜 {board.storyboard_number} 已更新：{', '.join(changed) or '无改动'}"

    async def _scene_id(self, value: object) -> int | None:
        """模型误填其他剧集或已删除场景时，不关联该场景。"""
        scene_id = _as_int(value)
        if scene_id is None:
            return None
        scene = await self.session.get(Scene, scene_id)
        if scene is None or scene.deleted_at or scene.drama_id != self.drama_id:
            return None
        return scene.id

    async def _next_storyboard_number(self) -> int:
        """模型没给编号时顺延，保证同一集内编号唯一。"""
        current = await self.session.scalar(
            select(func.max(Storyboard.storyboard_number)).where(
                Storyboard.episode_id == self.episode_id,
                Storyboard.deleted_at.is_(None),
            )
        )
        return int(current or 0) + 1

    async def _bind_storyboard_assets(
        self, board: Storyboard, item: dict[str, Any], replace: bool = False
    ) -> None:
        """写分镜-角色/道具关联，只接受属于本剧集且存在的 id。

        replace=True 时只清空「本次有传」的那一类关联：只改角色就动角色，
        不把道具关联一起清掉（update_storyboard 曾因此误删道具绑定）。
        """
        char_ids = set(_as_id_list(item.get("character_ids")))
        prop_ids = set(_as_id_list(item.get("prop_ids")))
        styling_map: dict[int, int] = {}
        if replace:
            if "character_ids" in item or "character_stylings" in item:
                previous = list(
                    await self.session.scalars(
                        select(StoryboardCharacter).where(
                            StoryboardCharacter.storyboard_id == board.id
                        )
                    )
                )
                if "character_ids" not in item:
                    char_ids = {link.character_id for link in previous}
                styling_map = {
                    link.character_id: link.styling_id
                    for link in previous
                    if link.styling_id is not None
                }
                await self.session.execute(
                    delete(StoryboardCharacter).where(StoryboardCharacter.storyboard_id == board.id)
                )
            if "prop_ids" in item:
                await self.session.execute(
                    delete(StoryboardProp).where(StoryboardProp.storyboard_id == board.id)
                )

        for pair in item.get("character_stylings") or []:
            if isinstance(pair, dict):
                cid = _as_int(pair.get("character_id"))
                sid = _as_int(pair.get("styling_id"))
                if cid is not None and pair.get("styling_id") is None:
                    styling_map.pop(cid, None)
                if cid is not None and sid is not None:
                    style = await self.session.get(CharacterStyling, sid)
                    if (
                        style
                        and not style.deleted_at
                        and style.drama_id == self.drama_id
                        and style.character_id == cid
                    ):
                        styling_map[cid] = sid

        for cid in char_ids:
            character = await self.session.get(Character, cid)
            if not character or character.deleted_at or character.drama_id != self.drama_id:
                continue
            self.session.add(
                StoryboardCharacter(
                    storyboard_id=board.id,
                    character_id=cid,
                    styling_id=styling_map.get(cid),
                )
            )
        for pid in prop_ids:
            prop = await self.session.get(Prop, pid)
            if not prop or prop.deleted_at or prop.drama_id != self.drama_id:
                continue
            self.session.add(StoryboardProp(storyboard_id=board.id, prop_id=pid))

    # ---- 提示词生成工具（prompt_generator）----
    async def _style_prompt(self) -> str:
        """读取剧集所选视觉风格的提示词前缀；未配置时返回空串。"""
        drama = await self.session.get(Drama, self.drama_id)
        if drama is None or not drama.style:
            return ""
        preset = await self.session.scalar(
            select(StylePreset).where(StylePreset.value == drama.style)
        )
        return (preset.prompt or "").strip() if preset is not None else ""

    @staticmethod
    def _inject_style(style: str, prompt: str) -> str:
        """把项目视觉风格注入最终提示词最前方；已包含风格前缀时不重复拼接。"""
        text = prompt.strip()
        if not style or text.startswith(style):
            return text
        return f"{style}\n{text}"

    async def read_characters(self, args: dict[str, Any]) -> str:
        """读取当前分集相关角色（含造型卡），供生成角色最终生图提示词。"""
        chars = await CharacterRepository(self.session).list(drama_id=self.drama_id, limit=500)
        linked = set(
            await self.session.scalars(
                select(EpisodeCharacter.character_id).where(
                    EpisodeCharacter.episode_id == self.episode_id
                )
            )
        )
        filtered = [c for c in chars if c.id in linked] or chars
        wanted = set(_as_id_list(args.get("character_ids")))
        if wanted:
            filtered = [c for c in filtered if c.id in wanted]
        styling_rows = (
            list(
                await self.session.scalars(
                    select(CharacterStyling)
                    .where(
                        CharacterStyling.character_id.in_([c.id for c in filtered]),
                        CharacterStyling.deleted_at.is_(None),
                    )
                    .order_by(CharacterStyling.sort_order, CharacterStyling.id)
                )
            )
            if filtered
            else []
        )
        stylings_by_char: dict[int, list[dict[str, Any]]] = {}
        for styling in styling_rows:
            stylings_by_char.setdefault(styling.character_id, []).append(
                {
                    "styling_id": styling.id,
                    "name": styling.name,
                    "styling": styling.styling,
                    "final_prompt": styling.final_prompt,
                }
            )
        items = [
            {
                "id": c.id,
                "name": c.name,
                "role": c.role,
                "appearance": c.appearance,
                "styling": c.styling,
                "personality": c.personality,
                "final_prompt": c.final_prompt,
                "linked_to_episode": c.id in linked,
                "stylings": stylings_by_char.get(c.id, []),
            }
            for c in filtered
        ]
        return json.dumps(items, ensure_ascii=False)

    async def read_scenes(self, args: dict[str, Any]) -> str:
        """读取当前分集相关场景，供生成场景最终生图提示词。"""
        scenes = await SceneRepository(self.session).list(drama_id=self.drama_id, limit=500)
        linked = set(
            await self.session.scalars(
                select(EpisodeScene.scene_id).where(EpisodeScene.episode_id == self.episode_id)
            )
        )
        filtered = [
            s for s in scenes if s.id in linked or s.episode_id == self.episode_id
        ] or scenes
        wanted = set(_as_id_list(args.get("scene_ids")))
        if wanted:
            filtered = [s for s in filtered if s.id in wanted]
        items = [
            {
                "id": s.id,
                "location": s.location,
                "time": s.time,
                "prompt": s.prompt,
                "lighting": s.lighting,
                "final_prompt": s.final_prompt,
                "linked_to_episode": s.id in linked,
            }
            for s in filtered
        ]
        return json.dumps(items, ensure_ascii=False)

    async def read_props(self, args: dict[str, Any]) -> str:
        """读取当前分集相关道具，供生成道具最终生图提示词。"""
        props = await PropRepository(self.session).list(drama_id=self.drama_id, limit=1000)
        linked = set(
            await self.session.scalars(
                select(EpisodeProp.prop_id).where(EpisodeProp.episode_id == self.episode_id)
            )
        )
        filtered = [p for p in props if p.id in linked] or props
        wanted = set(_as_id_list(args.get("prop_ids")))
        if wanted:
            filtered = [p for p in filtered if p.id in wanted]
        items = [
            {
                "id": p.id,
                "name": p.name,
                "type": p.type,
                "description": p.description,
                "prompt": p.prompt,
                "final_prompt": p.final_prompt,
                "linked_to_episode": p.id in linked,
            }
            for p in filtered
        ]
        return json.dumps(items, ensure_ascii=False)

    async def save_character_final_prompt(self, args: dict[str, Any]) -> str:
        """保存角色默认主造型的最终提示词（自动注入项目视觉风格）。"""
        character_id = _as_int(args.get("character_id"))
        prompt = str(args.get("prompt") or args.get("final_prompt") or "").strip()
        if character_id is None or not prompt:
            return "错误：需要提供 character_id 与非空 prompt"
        character = await self.session.get(Character, character_id)
        if character is None or character.deleted_at or character.drama_id != self.drama_id:
            return "错误：角色不存在或不属于当前剧集"
        final = self._inject_style(await self._style_prompt(), prompt)
        character.final_prompt = final
        await self.session.flush()
        return f"角色「{character.name}」最终提示词已保存（{len(final)} 字）"

    async def save_character_styling_final_prompt(self, args: dict[str, Any]) -> str:
        """保存角色特定造型卡的最终提示词（自动注入项目视觉风格）。"""
        styling_id = _as_int(args.get("styling_id"))
        prompt = str(args.get("prompt") or args.get("final_prompt") or "").strip()
        if styling_id is None or not prompt:
            return "错误：需要提供 styling_id 与非空 prompt"
        styling = await self.session.get(CharacterStyling, styling_id)
        if styling is None or styling.deleted_at or styling.drama_id != self.drama_id:
            return "错误：造型卡不存在或不属于当前剧集"
        final = self._inject_style(await self._style_prompt(), prompt)
        styling.final_prompt = final
        await self.session.flush()
        return f"造型卡「{styling.name}」最终提示词已保存（{len(final)} 字）"

    async def save_scene_final_prompt(self, args: dict[str, Any]) -> str:
        """保存场景最终提示词（自动注入项目视觉风格）。"""
        scene_id = _as_int(args.get("scene_id"))
        prompt = str(args.get("prompt") or args.get("final_prompt") or "").strip()
        if scene_id is None or not prompt:
            return "错误：需要提供 scene_id 与非空 prompt"
        scene = await self.session.get(Scene, scene_id)
        if scene is None or scene.deleted_at or scene.drama_id != self.drama_id:
            return "错误：场景不存在或不属于当前剧集"
        final = self._inject_style(await self._style_prompt(), prompt)
        scene.final_prompt = final
        await self.session.flush()
        return f"场景「{scene.location}」最终提示词已保存（{len(final)} 字）"

    async def save_prop_final_prompt(self, args: dict[str, Any]) -> str:
        """保存道具最终提示词（自动注入项目视觉风格）。"""
        prop_id = _as_int(args.get("prop_id"))
        prompt = str(args.get("prompt") or args.get("final_prompt") or "").strip()
        if prop_id is None or not prompt:
            return "错误：需要提供 prop_id 与非空 prompt"
        prop = await self.session.get(Prop, prop_id)
        if prop is None or prop.deleted_at or prop.drama_id != self.drama_id:
            return "错误：道具不存在或不属于当前剧集"
        final = self._inject_style(await self._style_prompt(), prompt)
        prop.final_prompt = final
        await self.session.flush()
        return f"道具「{prop.name}」最终提示词已保存（{len(final)} 字）"

    # ---- 通用 ----
    @staticmethod
    def _extract_list(args: dict[str, Any], key: str) -> list[dict[str, Any]]:
        """从工具参数里取出对象数组，容错模型把数组直接塞进 args 的情况。"""
        value = args.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
        if isinstance(args.get("items"), list):
            return [x for x in args["items"] if isinstance(x, dict)]
        return []

    async def _link(self, model: type, field: str, target_id: int) -> None:
        """建立分集-资产关联，已存在则跳过。"""
        col = getattr(model, field)
        dup = await self.session.scalar(
            select(model).where(
                model.episode_id == self.episode_id,
                col == target_id,  # type: ignore[attr-defined]
            )
        )
        if dup is None:
            self.session.add(model(episode_id=self.episode_id, **{field: target_id}))

    async def execute(self, name: str, args: dict[str, Any]) -> str:
        """按工具名分发；未知工具返回错误串而非抛异常，便于 LLM 自检。"""
        handlers = {
            "read_episode_script": self.read_episode_script,
            "save_script": self.save_script,
            "read_script_for_extraction": self.read_script_for_extraction,
            "read_existing_characters": self.read_existing_characters,
            "read_existing_scenes": self.read_existing_scenes,
            "read_existing_props": self.read_existing_props,
            "save_dedup_characters": self.save_dedup_characters,
            "save_dedup_scenes": self.save_dedup_scenes,
            "save_dedup_props": self.save_dedup_props,
            "read_storyboard_context": self.read_storyboard_context,
            "save_storyboards": self.save_storyboards,
            "update_storyboard": self.update_storyboard,
            "read_characters": self.read_characters,
            "read_scenes": self.read_scenes,
            "read_props": self.read_props,
            "save_character_final_prompt": self.save_character_final_prompt,
            "save_character_styling_final_prompt": self.save_character_styling_final_prompt,
            "save_scene_final_prompt": self.save_scene_final_prompt,
            "save_prop_final_prompt": self.save_prop_final_prompt,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"错误：未知工具 {name}"
        return await handler(args)


# ---- OpenAI tools 定义 ----
def _tool(name: str, description: str, properties: dict[str, object], required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


SCRIPT_REWRITER_TOOLS: list[dict[str, object]] = [
    _tool(
        "read_episode_script",
        "读取当前分集的小说原文，无参数。",
        {},
        [],
    ),
    _tool(
        "save_script",
        "保存改写后的完整格式化剧本。",
        {"content": {"type": "string", "description": "完整的格式化剧本正文"}},
        ["content"],
    ),
]

_EXTRACT_ARGS = {
    "characters": {
        "type": "array",
        "description": "角色数组",
        "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "role": {"type": "string"},
                "appearance": {"type": "string"},
                "styling": {"type": "string"},
                "description": {"type": "string"},
                "stylings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "styling": {"type": "string"},
                        },
                    },
                },
            },
            "required": ["name"],
        },
    }
}
_SCENE_ARGS = {
    "scenes": {
        "type": "array",
        "description": "场景数组",
        "items": {
            "type": "object",
            "properties": {
                "location": {"type": "string"},
                "time": {"type": "string"},
                "prompt": {"type": "string"},
                "lighting": {"type": "string"},
            },
            "required": ["location", "time"],
        },
    }
}
_PROP_ARGS = {
    "props": {
        "type": "array",
        "description": "道具数组，没有符合条件的道具时传空数组",
        "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "type": {"type": "string"},
                "description": {"type": "string"},
            },
            "required": ["name"],
        },
    }
}

EXTRACTOR_TOOLS: list[dict[str, object]] = [
    _tool("read_script_for_extraction", "读取当前分集的格式化剧本，无参数。", {}, []),
    _tool("read_existing_characters", "读取剧集已有角色及当前集关联情况，无参数。", {}, []),
    _tool("read_existing_scenes", "读取剧集已有场景及当前集关联情况，无参数。", {}, []),
    _tool("read_existing_props", "读取剧集已有道具及当前集关联情况，无参数。", {}, []),
    _tool("save_dedup_characters", "去重保存角色并关联到当前集。", _EXTRACT_ARGS, ["characters"]),
    _tool("save_dedup_scenes", "去重保存场景并关联到当前集。", _SCENE_ARGS, ["scenes"]),
    _tool("save_dedup_props", "去重保存道具并关联到当前集。", _PROP_ARGS, ["props"]),
]

_STORYBOARD_ITEM = {
    "type": "object",
    "description": "一个分镜段落，对应一个视频生成任务",
    "properties": {
        "script_scene": {"type": "integer", "description": "原剧本场号，S03 填 3，非资产 id"},
        "shot_number": {"type": "integer", "description": "段落序号，按顺序递增，从 1 开始"},
        "title": {"type": "string", "description": "3-5 字镜头标题"},
        "location": {"type": "string", "description": "地点"},
        "time": {"type": "string", "description": "具体时分与光线"},
        "shot_type": {"type": "string", "description": "景别，如 中景+特写"},
        "angle": {"type": "string", "description": "角度：平视/仰视/俯视/侧面/背面"},
        "movement": {"type": "string", "description": "运镜：固定/推镜/拉镜/摇镜/跟镜/移镜"},
        "description": {
            "type": "string",
            "description": (
                "画面描述：按【镜头1】【镜头2】…逐子镜头写画面与听到的内容，"
                "台词写「角色名说：「台词」」，旁白写「旁白：内容」"
            ),
        },
        "result": {"type": "string", "description": "段落结尾的即时后果与视觉细节"},
        "atmosphere": {"type": "string", "description": "光线、色调、声音与整体氛围"},
        "image_prompt": {
            "type": "string",
            "description": "首帧静帧提示词（构图、角色外观、环境光线）",
        },
        "video_prompt": {
            "type": "string",
            "description": (
                "视频提示词：按子镜头标注连续起止秒数，每镜一行，用 @角色名/@场景名 引用，"
                "含画面、动作、景别与该段台词"
            ),
        },
        "bgm_prompt": {"type": "string", "description": "配乐提示（简洁短语）"},
        "sound_effect": {"type": "string", "description": "音效提示（简洁短语）"},
        "duration": {
            "type": "integer",
            "description": "段落总时长，单位秒，按本次视频模型的时长限制填写",
        },
        "scene_id": {"type": "integer", "description": "匹配到的场景 id，无匹配则不填"},
        "character_ids": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "本段出场的角色 id 列表，空镜可传空数组",
        },
        "character_stylings": {
            "type": "array",
            "description": "指定造型卡：[{character_id, styling_id}]，用默认造型时不传",
            "items": {
                "type": "object",
                "properties": {
                    "character_id": {"type": "integer"},
                    "styling_id": {"type": "integer"},
                },
                "required": ["character_id", "styling_id"],
            },
        },
        "prop_ids": {
            "type": "array",
            "items": {"type": "integer"},
            "description": "本段出现的关键道具 id 列表",
        },
    },
    "required": [
        "shot_number", "description", "image_prompt", "video_prompt", "duration", "result"
    ],
}

STORYBOARD_TOOLS: list[dict[str, object]] = [
    _tool(
        "read_storyboard_context",
        "读取分镜拆解上下文：剧本、角色（含造型卡）、场景、道具与已有分镜摘要，无参数。",
        {},
        [],
    ),
    _tool(
        "save_storyboards",
        "批量保存分镜段落。第一批必须带 replace_existing=true 以清空该集旧分镜，后续批次省略。",
        {
            "storyboards": {
                "type": "array",
                "description": "分镜段落数组，每批最多 8 个",
                "items": _STORYBOARD_ITEM,
            },
            "replace_existing": {
                "type": "boolean",
                "description": "是否先清空该集已有分镜；仅第一批传 true",
            },
        },
        ["storyboards"],
    ),
    _tool(
        "update_storyboard",
        "更新单个分镜的指定字段（未提供的字段保持不变）。",
        {
            "storyboard_id": {"type": "integer", "description": "分镜 id"},
            "shot_number": {"type": "integer", "description": "段落序号，可用它代替 storyboard_id"},
            **_STORYBOARD_ITEM["properties"],
        },
        [],
    ),
]

_PROMPT_FIELD = {
    "type": "string",
    "description": "完整的最终提示词正文（不含项目视觉风格词，工具会自动注入）",
}

PROMPT_GENERATOR_TOOLS: list[dict[str, object]] = [
    _tool(
        "read_characters",
        "读取当前分集相关角色（含造型卡列表与已有最终提示词）。",
        {
            "character_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "可选：只读取指定角色 id",
            }
        },
        [],
    ),
    _tool(
        "read_scenes",
        "读取当前分集相关场景（含已有最终提示词）。",
        {
            "scene_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "可选：只读取指定场景 id",
            }
        },
        [],
    ),
    _tool(
        "read_props",
        "读取当前分集相关道具（含已有最终提示词）。",
        {
            "prop_ids": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "可选：只读取指定道具 id",
            }
        },
        [],
    ),
    _tool(
        "read_storyboard_context",
        "读取分镜上下文；本流程会返回每个分镜的台词描述、氛围与绑定的场景/角色/道具。",
        {},
        [],
    ),
    _tool(
        "update_storyboard",
        "更新单个分镜的提示词字段（视频提示词只传 storyboard_id 与 video_prompt）。",
        {
            "storyboard_id": {"type": "integer", "description": "分镜 id"},
            "shot_number": {"type": "integer", "description": "段落序号，可用它代替 storyboard_id"},
            "video_prompt": {
                "type": "string",
                "description": "按 3 秒一段换行的视频提示词，用 @角色名/@场景名 引用",
            },
        },
        [],
    ),
    _tool(
        "save_character_final_prompt",
        "保存角色默认主造型的最终生图提示词（自动注入项目视觉风格）。",
        {"character_id": {"type": "integer", "description": "角色 id"}, "prompt": _PROMPT_FIELD},
        ["character_id", "prompt"],
    ),
    _tool(
        "save_character_styling_final_prompt",
        "保存角色特定造型卡的最终生图提示词（自动注入项目视觉风格）。",
        {"styling_id": {"type": "integer", "description": "造型卡 id"}, "prompt": _PROMPT_FIELD},
        ["styling_id", "prompt"],
    ),
    _tool(
        "save_scene_final_prompt",
        "保存场景最终生图提示词（必须是无人物的空镜，自动注入项目视觉风格）。",
        {"scene_id": {"type": "integer", "description": "场景 id"}, "prompt": _PROMPT_FIELD},
        ["scene_id", "prompt"],
    ),
    _tool(
        "save_prop_final_prompt",
        "保存道具最终生图提示词（白底单品，自动注入项目视觉风格）。",
        {"prop_id": {"type": "integer", "description": "道具 id"}, "prompt": _PROMPT_FIELD},
        ["prop_id", "prompt"],
    ),
]
