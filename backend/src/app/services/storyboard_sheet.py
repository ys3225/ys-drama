"""分镜表模板与导入：CSV / XLSX / JSON 的预览校验与落库（按镜号覆盖或追加）。

约定：
    - 模板列名用中文表头，同时兼容常见别名与英文字段名；
    - 先预览（解析+逐行校验+匹配提示），用户核对后再提交；
    - 同镜号的已有分镜：只更新文本/时长/绑定，保留旧视频、首尾帧与状态；
      空白单元格不覆盖已有内容（避免漏填导致字段被清空）；
    - 覆盖前把旧分镜字段写入 episode_snapshots（snapshot_type=storyboard_import）；
    - 导入后不自动合成：有旧成片时仅把 episodes.video_stale 置 True。
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools.agent_tools import normalize_location, normalize_name
from app.core.response import now
from app.models.asset import (
    Character,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.drama import Episode, EpisodeSnapshot
from app.models.import_job import ImportBatch
from app.services import video_import as vi

SHEET_EXT = {".csv", ".tsv", ".xlsx", ".json"}
MAX_SHEET_BYTES = 5 * 1024 * 1024

TEXT_FIELDS: tuple[str, ...] = (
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
FIELD_LIMITS = {
    "title": 200,
    "location": 200,
    "time": 100,
    "shot_type": 100,
    "angle": 100,
    "movement": 200,
    "description": 8000,
    "result": 2000,
    "atmosphere": 500,
    "image_prompt": 4000,
    "video_prompt": 4000,
    "bgm_prompt": 500,
    "sound_effect": 500,
}

# 模板展示列（也是 JSON 导出的字段顺序）
TEMPLATE_COLUMNS: list[tuple[str, str]] = [
    ("storyboard_number", "镜号"),
    ("title", "标题"),
    ("script_scene", "段落"),
    ("location", "场景"),
    ("time", "时间"),
    ("shot_type", "景别"),
    ("angle", "角度"),
    ("movement", "运镜"),
    ("description", "画面描述"),
    ("video_prompt", "视频提示词"),
    ("image_prompt", "图片提示词"),
    ("atmosphere", "氛围"),
    ("bgm_prompt", "配乐提示"),
    ("sound_effect", "音效"),
    ("duration", "时长(秒)"),
    ("character_names", "角色"),
    ("prop_names", "道具"),
]

TEMPLATE_SAMPLES: list[dict[str, object]] = [
    {
        "storyboard_number": 1,
        "title": "悟空出世",
        "script_scene": 1,
        "location": "花果山",
        "time": "清晨",
        "shot_type": "远景",
        "angle": "平视",
        "movement": "缓缓推近",
        "description": "孙悟空立于山巅，金箍棒斜指苍穹，高声说：「俺老孙来也！」",
        "video_prompt": (
            "孙悟空身穿黄金甲、红色战袍，头戴雉鸡翎冠，立于花果山巅，"
            "将金箍棒高高举起；镜头缓缓推近，云海翻涌，红袍猎猎，史诗远景，电影级光影。"
        ),
        "image_prompt": "黄金甲红袍的孙悟空立于花果山巅，金箍棒斜指苍穹，云海翻涌，电影级光影",
        "atmosphere": "壮阔",
        "bgm_prompt": "磅礴鼓点渐起",
        "sound_effect": "山风呼啸，远处隐约雷声",
        "duration": 5,
        "character_names": ["孙悟空"],
        "prop_names": ["金箍棒"],
    },
    {
        "storyboard_number": 2,
        "title": "哪吒来战",
        "script_scene": 1,
        "location": "南天门外云海",
        "time": "白日",
        "shot_type": "全景",
        "angle": "平视",
        "movement": "横移跟随",
        "description": "哪吒脚踏风火轮俯冲而来，混天绫如火龙盘旋，与孙悟空隔云对峙，哪吒喝道：「泼猴受死！」",
        "video_prompt": (
            "哪吒脚踏风火轮、手持火尖枪从左侧云端俯冲迎上，混天绫化作一条火龙在长空盘旋；"
            "镜头向左横移跟随，火焰与金光相撞，红袍猎猎，云海翻腾。"
        ),
        "image_prompt": "哪吒脚踏风火轮手持火尖枪俯冲，混天绫化作火龙，云海翻腾",
        "atmosphere": "紧张",
        "bgm_prompt": "急促鼓点与铜锣",
        "sound_effect": "火焰呼啸，风火轮旋转",
        "duration": 5,
        "character_names": ["哪吒", "孙悟空"],
        "prop_names": ["火尖枪", "混天绫"],
    },
    {
        "storyboard_number": 3,
        "title": "大圣问天",
        "script_scene": 2,
        "location": "凌霄宝殿",
        "time": "破晓",
        "shot_type": "史诗大远景",
        "angle": "低角度",
        "movement": "固定镜头",
        "description": "孙悟空背对镜头立于云端，背对镜头说：「这天上地下，谁还能拦我！」",
        "video_prompt": (
            "孙悟空背对镜头站在云海之巅，双手将金箍棒高高举向破晓天空；"
            "前方凌霄宝殿金顶辉煌，十万天兵列阵如海，金色朝霞照亮整片天宫，云海翻腾。"
        ),
        "image_prompt": "孙悟空背对镜头举棒指天，十万天兵列阵，凌霄宝殿金色朝霞，史诗大远景",
        "atmosphere": "庄严震撼",
        "bgm_prompt": "恢弘交响高潮",
        "sound_effect": "旌旗猎猎，云海风声",
        "duration": 5,
        "character_names": ["孙悟空"],
        "prop_names": ["金箍棒"],
    },
]


def _as_text(value: object) -> str:
    """单元格统一转文本：整数型浮点不带 .0，日期转 ISO。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (list, tuple)):
        return "、".join(_as_text(item) for item in value if _as_text(item))
    return str(value).strip()


def _norm_header(raw: object) -> str:
    return re.sub(r"\s+", "", _as_text(raw)).lower().lstrip("\ufeff")


_ALIASES: dict[str, tuple[str, ...]] = {
    "storyboard_number": ("镜号", "镜头号", "分镜号", "编号", "序号", "shot", "no", "storyboard_number", "shot_number"),
    "title": ("标题", "分镜标题", "title"),
    "script_scene": ("段落", "段落号", "场次", "script_scene"),
    "location": ("场景", "地点", "location"),
    "time": ("时间", "time"),
    "shot_type": ("景别", "shot_type"),
    "angle": ("角度", "angle"),
    "movement": ("运镜", "镜头运动", "movement"),
    "description": ("画面描述", "描述", "分镜描述", "画面", "description"),
    "video_prompt": ("视频提示词", "视频prompt", "视频描述", "video_prompt"),
    "image_prompt": ("图片提示词", "首帧提示词", "image_prompt"),
    "atmosphere": ("氛围", "atmosphere"),
    "bgm_prompt": ("配乐提示", "配乐", "bgm", "bgm_prompt"),
    "sound_effect": ("音效", "sound_effect"),
    "duration": ("时长(秒)", "时长（秒）", "时长", "秒", "duration"),
    "character_names": ("角色", "角色名", "characters", "character_names"),
    "prop_names": ("道具", "道具名", "props", "prop_names"),
    "result": ("结果", "画面结果", "result"),
}
HEADER_MAP: dict[str, str] = {}
for _key, _aliases in _ALIASES.items():
    for _alias in _aliases:
        HEADER_MAP[_norm_header(_alias)] = _key


def _parse_positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value > 0 else None
    raw = _as_text(value)
    if not raw:
        return None
    match = re.fullmatch(r"第?\s*0*(\d+)\s*镜?", raw)
    if not match:
        return None
    number = int(match.group(1))
    return number if number > 0 else None


def _parse_names(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw_items = [_as_text(item) for item in value]
    else:
        raw_items = re.split(r"[,，、;；|/\n]+", _as_text(value))
    names: list[str] = []
    for item in raw_items:
        clean = item.strip()
        if clean and clean not in names:
            names.append(clean)
    return names


def template_bytes(fmt: str) -> tuple[bytes, str, str]:
    """生成模板文件字节、MIME 与下载文件名。"""
    if fmt == "csv":
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow([header for _, header in TEMPLATE_COLUMNS])
        for sample in TEMPLATE_SAMPLES:
            writer.writerow([_as_text(sample.get(key)) for key, _ in TEMPLATE_COLUMNS])
        return ("\ufeff" + buffer.getvalue()).encode("utf-8"), "text/csv; charset=utf-8", "storyboard-template.csv"

    if fmt == "json":
        rows = [
            {
                key: (
                    sample.get(key)
                    if key in {"character_names", "prop_names", "storyboard_number", "script_scene", "duration"}
                    else _as_text(sample.get(key))
                )
                for key, _ in TEMPLATE_COLUMNS
            }
            for sample in TEMPLATE_SAMPLES
        ]
        payload = {"storyboards": rows}
        body = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        return body.encode("utf-8"), "application/json; charset=utf-8", "storyboard-template.json"

    if fmt == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "分镜表"
        sheet.append([header for _, header in TEMPLATE_COLUMNS])
        for sample in TEMPLATE_SAMPLES:
            sheet.append(
                [
                    (
                        "、".join(sample[key]) if key in {"character_names", "prop_names"} else sample.get(key)
                    )
                    for key, _ in TEMPLATE_COLUMNS
                ]
            )
        header_fill = PatternFill("solid", fgColor="2F5597")
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
        widths = [8, 14, 8, 16, 10, 10, 8, 12, 42, 48, 36, 12, 18, 20, 10, 16, 16]
        for index, width in enumerate(widths, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = width
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "A2"
        buffer_bytes = io.BytesIO()
        workbook.save(buffer_bytes)
        workbook.close()
        return (
            buffer_bytes.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "storyboard-template.xlsx",
        )

    raise vi.ImportFailure(422, "模板格式仅支持 csv / xlsx / json")


def _read_grid(raw: bytes, extension: str) -> tuple[list[list[object]], str]:
    """读取 CSV/TSV/XLSX 为二维表；JSON 单独走 `_read_json_rows`。"""
    if extension in {".csv", ".tsv"}:
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                content = raw.decode("gb18030")
            except UnicodeDecodeError as exc:
                raise vi.ImportFailure(422, "无法识别表格文件编码，请另存为 UTF-8 CSV") from exc
        if b"\x00" in raw:
            raise vi.ImportFailure(422, "表格文件不是纯文本，请上传 CSV 或 XLSX")
        delimiter = "\t" if extension == ".tsv" else ","
        if extension == ".csv":
            sample_line = next((line for line in content.splitlines() if line.strip()), "")
            if sample_line and "," not in sample_line:
                for candidate in ("\t", ";", "|"):
                    if candidate in sample_line:
                        delimiter = candidate
                        break
        reader = csv.reader(io.StringIO(content), delimiter=delimiter)
        return [list(row) for row in reader], "csv" if delimiter == "," else "tsv"

    if extension == ".xlsx":
        try:
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - openpyxl 的异常类型较多
            raise vi.ImportFailure(422, "无法解析 XLSX，请确认文件未损坏且不是加密文档") from exc
        try:
            sheet = workbook.active
            grid = [list(row) for row in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
        return grid, "xlsx"

    raise vi.ImportFailure(415, "分镜表仅支持 csv / xlsx / json 文件")


def _read_json_rows(raw: bytes) -> list[dict[str, object]]:
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise vi.ImportFailure(422, "JSON 分镜表格式不合法，请检查语法") from exc
    if isinstance(payload, dict):
        for key in ("storyboards", "rows", "data", "items"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
    if not isinstance(payload, list):
        raise vi.ImportFailure(422, "JSON 分镜表应为数组，或包含 storyboards 数组的对象")
    rows: list[dict[str, object]] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise vi.ImportFailure(422, f"JSON 第 {index} 项不是对象")
        rows.append(item)
    return rows


def _normalize_names_list(value: object) -> list[str] | None:
    if value is None:
        return None
    return _parse_names(value)


def _normalize_row(
    data: dict[str, object], row_no: int
) -> tuple[dict[str, object] | None, list[str], list[str]]:
    """校验并归一化单行；返回 (行字段, 错误列表, 警告列表)。"""
    errors: list[str] = []
    warnings: list[str] = []
    number = _parse_positive_int(data.get("storyboard_number"))
    if number is None:
        errors.append("镜号必须是正整数")

    fields: dict[str, object] = {}
    for field in TEXT_FIELDS:
        raw = _as_text(data.get(field))
        limit = FIELD_LIMITS[field]
        if len(raw) > limit:
            errors.append(f"{field} 超过 {limit} 字")
            raw = raw[:limit]
        fields[field] = raw

    if not fields["description"] and not fields["video_prompt"]:
        errors.append("画面描述与视频提示词不能同时为空")
    elif not fields["video_prompt"]:
        fields["video_prompt"] = fields["description"]
        warnings.append("视频提示词为空，已用画面描述代替")

    script_scene: int | None = None
    raw_scene = _as_text(data.get("script_scene"))
    if raw_scene:
        match = re.fullmatch(r"0*(\d+)", raw_scene)
        if match:
            script_scene = int(match.group(1))
        else:
            warnings.append("段落号不是非负整数，已忽略")

    duration: int | None = None
    raw_duration = _as_text(data.get("duration"))
    if raw_duration:
        parsed = _parse_positive_int(raw_duration)
        if parsed is None or parsed > 60:
            errors.append("时长需为 1-60 之间的整数（秒）")
        else:
            duration = parsed

    character_names = _normalize_names_list(data.get("character_names"))
    prop_names = _normalize_names_list(data.get("prop_names"))

    row: dict[str, object] = {
        "row": row_no,
        "storyboard_number": number if number is not None else 0,
        "script_scene": script_scene,
        "duration": duration,
        **fields,
        "errors": errors,
        "warnings": warnings,
    }
    if character_names is not None:
        row["character_names"] = character_names
    if prop_names is not None:
        row["prop_names"] = prop_names
    if number is None:
        return None, errors, warnings
    return row, errors, warnings


async def _lookups(
    session: AsyncSession, drama_id: int | None, episode_id: int | None = None
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """剧内名称/地点 → 资产 id 的映射；找不到的不会创建，只提示未匹配。"""
    chars: dict[str, int] = {}
    props: dict[str, int] = {}
    scenes: dict[str, int] = {}
    if not drama_id:
        return chars, props, scenes
    for cid, name in await session.execute(
        select(Character.id, Character.name)
        .where(Character.drama_id == drama_id, Character.deleted_at.is_(None))
        .order_by(Character.id)
    ):
        key = normalize_name(name or "")
        if key and key not in chars:
            chars[key] = cid
    for pid, name in await session.execute(
        select(Prop.id, Prop.name)
        .where(Prop.drama_id == drama_id, Prop.deleted_at.is_(None))
        .order_by(Prop.id)
    ):
        key = normalize_name(name or "")
        if key and key not in props:
            props[key] = pid
    scene_rows = list(
        await session.execute(
            select(Scene.id, Scene.location, Scene.episode_id)
            .where(Scene.drama_id == drama_id, Scene.deleted_at.is_(None))
            .order_by(Scene.id)
        )
    )
    # 先登记本集场景，再登记全剧公共场景，保证同名时优先命中当前集
    if episode_id:
        scene_rows.sort(key=lambda row: 0 if row[2] == episode_id else 1)
    for sid, location, _ in scene_rows:
        key = normalize_location(location or "")
        if key and key not in scenes:
            scenes[key] = sid
    return chars, props, scenes


async def _parse_sheet(
    session: AsyncSession, raw: bytes, filename: str, episode_id: int | None, drama_id: int | None
) -> dict[str, object]:
    if len(raw) > MAX_SHEET_BYTES:
        raise vi.ImportFailure(413, f"分镜表超过大小上限（{MAX_SHEET_BYTES // (1024 * 1024)}MB）")
    extension = Path(filename).suffix.lower()
    if extension not in SHEET_EXT:
        raise vi.ImportFailure(415, "分镜表仅支持 csv / xlsx / json 文件")
    if not raw:
        raise vi.ImportFailure(422, "分镜表是空文件")

    resolved_episode: Episode | None = None
    if episode_id is not None:
        resolved_episode = await session.scalar(
            select(Episode).where(Episode.id == episode_id, Episode.deleted_at.is_(None))
        )
        if resolved_episode is None:
            episode_id = None
        else:
            drama_id = resolved_episode.drama_id
    existing_numbers: set[int] = set()
    if resolved_episode is not None:
        existing_numbers = set(
            await session.scalars(
                select(Storyboard.storyboard_number).where(
                    Storyboard.episode_id == resolved_episode.id,
                    Storyboard.deleted_at.is_(None),
                )
            )
        )
    chars, props, scenes = await _lookups(session, drama_id, resolved_episode.id if resolved_episode else None)

    rows_out: list[dict[str, object]] = []
    column_errors: list[str] = []
    recognized: list[dict[str, str]] = []
    unknown_columns: list[str] = []
    fmt = extension.lstrip(".")

    if extension == ".json":
        try:
            json_rows = _read_json_rows(raw)
        except vi.ImportFailure as exc:
            # JSON 结构不合法时也走预览接口的 422
            raise exc
        if not json_rows:
            column_errors.append("JSON 分镜表没有数据行")
        # JSON 键做别名归一；保留列存在性信息
        normalized_keys: dict[str, str] = {}
        for item in json_rows:
            for key in item:
                canonical = HEADER_MAP.get(_norm_header(key))
                if canonical:
                    normalized_keys[key] = canonical
                else:
                    if key not in unknown_columns:
                        unknown_columns.append(str(key))
        recognized = [
            {"key": key, "header": header}
            for key, header in TEMPLATE_COLUMNS
            if key in set(normalized_keys.values())
        ]
        missing = []
        present = set(normalized_keys.values())
        if "storyboard_number" not in present:
            missing.append("镜号（storyboard_number）")
        if "description" not in present and "video_prompt" not in present:
            missing.append("画面描述或视频提示词")
        if missing:
            column_errors.append("缺少必填列：" + "、".join(missing))
        seen_numbers: set[int] = set()
        for index, item in enumerate(json_rows, start=1):
            mapped: dict[str, object] = {}
            for raw_key, value in item.items():
                canonical = normalized_keys.get(raw_key)
                if canonical:
                    mapped[canonical] = value
            row, errors, warnings = _normalize_row(mapped, index + 1)
            if row is not None:
                number = int(row["storyboard_number"])
                if number in seen_numbers:
                    errors.append(f"镜号 {number} 重复")
                    row["errors"] = errors
                seen_numbers.add(number)
                _annotate_row(row, existing_numbers, chars, props, scenes)
                rows_out.append(row)
            else:
                rows_out.append(
                    {
                        "row": index + 1,
                        "storyboard_number": 0,
                        "errors": errors,
                        "warnings": warnings,
                    }
                )
    else:
        grid, fmt = _read_grid(raw, extension)
        header_index: int | None = None
        for index, grid_row in enumerate(grid):
            if any(_as_text(cell) for cell in grid_row):
                header_index = index
                break
        if header_index is None:
            column_errors.append("分镜表没有表头")
        else:
            mapping: dict[str, int] = {}
            for col, cell in enumerate(grid[header_index]):
                raw_header = _as_text(cell)
                if not raw_header:
                    continue
                canonical = HEADER_MAP.get(_norm_header(raw_header))
                if canonical is None:
                    unknown_columns.append(raw_header)
                    continue
                if canonical in mapping:
                    column_errors.append(f"表头重复：{raw_header}")
                    continue
                mapping[canonical] = col
                recognized.append({"key": canonical, "header": TEMPLATE_HEADERS.get(canonical, raw_header)})
            missing = []
            if "storyboard_number" not in mapping:
                missing.append("镜号")
            if "description" not in mapping and "video_prompt" not in mapping:
                missing.append("画面描述或视频提示词")
            if missing:
                column_errors.append("缺少必填列：" + "、".join(missing))

            seen_numbers = set()
            for offset, grid_row in enumerate(grid[header_index + 1 :]):
                cells = {
                    key: (grid_row[col] if col < len(grid_row) else None)
                    for key, col in mapping.items()
                }
                if not any(_as_text(value) for value in cells.values()):
                    continue
                row_no = header_index + 2 + offset
                row, errors, warnings = _normalize_row(cells, row_no)
                # _annotate_row 依赖缺失键表示「表中没有该列」
                if row is not None:
                    number = int(row["storyboard_number"])
                    if number in seen_numbers:
                        errors.append(f"镜号 {number} 重复")
                        row["errors"] = errors
                    seen_numbers.add(number)
                    _annotate_row(row, existing_numbers, chars, props, scenes)
                    rows_out.append(row)
                else:
                    rows_out.append(
                        {
                            "row": row_no,
                            "storyboard_number": 0,
                            "errors": errors,
                            "warnings": warnings,
                        }
                    )

    if column_errors:
        # 表头本身有问题（缺必填列/重复列）时不再给出行级假结果，只返回列错误。
        rows_out = []

    invalid = sum(1 for row in rows_out if row.get("errors"))
    warnings_count = sum(len(row.get("warnings") or []) for row in rows_out)
    create_count = sum(1 for row in rows_out if not row.get("errors") and not row.get("exists"))
    replace_count = sum(1 for row in rows_out if not row.get("errors") and row.get("exists"))
    return {
        "filename": filename,
        "format": fmt,
        "columns": recognized,
        "unknown_columns": unknown_columns,
        "missing_required": column_errors,
        "rows": rows_out,
        "error": "；".join(column_errors) if column_errors else None,
        "summary": {
            "total": len(rows_out),
            "valid": len(rows_out) - invalid,
            "invalid": invalid,
            "warnings": warnings_count,
            "create": create_count,
            "replace": replace_count,
        },
    }


TEMPLATE_HEADERS: dict[str, str] = {key: header for key, header in TEMPLATE_COLUMNS}


def _annotate_row(
    row: dict[str, object],
    existing_numbers: set[int],
    chars: dict[str, int],
    props: dict[str, int],
    scenes: dict[str, int],
) -> None:
    """给预览行补充存在性/动作与未匹配资产提示。"""
    number = row.get("storyboard_number")
    exists = bool(number) and int(number) in existing_numbers
    row["exists"] = exists
    row["action"] = "replace" if exists else "create"

    unmatched_chars = [
        name for name in (row.get("character_names") or []) if normalize_name(name) not in chars
    ]
    unmatched_props = [
        name for name in (row.get("prop_names") or []) if normalize_name(name) not in props
    ]
    unmatched_location: str | None = None
    location = str(row.get("location") or "").strip()
    if location and normalize_location(location) not in scenes:
        unmatched_location = location
    # 标记只放在未匹配名称上；是否产生提示由前端/结果表展示
    row["unmatched_characters"] = unmatched_chars
    row["unmatched_props"] = unmatched_props
    row["unmatched_location"] = unmatched_location


async def preview_sheet(
    session: AsyncSession,
    raw: bytes,
    filename: str,
    episode_id: int | None = None,
    drama_id: int | None = None,
) -> dict[str, object]:
    """预览解析：不写库，返回列映射、逐行结果与错误。"""
    return await _parse_sheet(session, raw, filename, episode_id, drama_id)


def _payload_rows(payload_rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return payload_rows


def _as_int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    raw = _as_text(value)
    return int(raw) if raw.isdigit() else None


async def commit_sheet(
    session: AsyncSession, batch_id: int, payload: dict[str, object]
) -> dict[str, object]:
    """提交已预览的分镜表：同镜号覆盖文本（保留媒体），新镜号追加。"""
    import json as _json

    mode = str(payload.get("mode") or "upsert")
    if mode != "upsert":
        raise vi.ImportFailure(422, "分镜表导入仅支持 upsert（同镜号覆盖、新镜号追加）")
    filename = vi._safe_name(str(payload.get("filename") or "分镜表"))
    raw_rows = payload.get("rows")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise vi.ImportFailure(422, "分镜表没有可导入的行")

    try:
        await session.execute(text("BEGIN IMMEDIATE"))
        batch = await vi._load_batch(session, batch_id)
        episode = await session.scalar(
            select(Episode)
            .where(Episode.id == batch.episode_id, Episode.deleted_at.is_(None))
            .execution_options(populate_existing=True)
        )
        if episode is None:
            raise vi.ImportFailure(404, "目标分集不存在或已删除")

        normalized: list[dict[str, object]] = []
        errors: list[str] = []
        seen_numbers: set[int] = set()
        for index, raw in enumerate(raw_rows):
            if not isinstance(raw, dict):
                errors.append(f"第 {index + 1} 行不是对象")
                continue
            row_no = _as_int_or_none(raw.get("row")) or index + 1
            # 只透传导入字段，忽略前端附带的 errors/exists/action 等展示字段
            mapped = {key: raw.get(key) for key in (
                "storyboard_number", "script_scene", "duration",
                *TEXT_FIELDS, "character_names", "prop_names",
            ) if key in raw}
            row, row_errors, _warnings = _normalize_row(mapped, row_no)
            if row is None or row_errors:
                detail = "；".join(row_errors) or "字段不合法"
                errors.append(f"第 {row_no} 行：{detail}")
                continue
            number = int(row["storyboard_number"])
            if number in seen_numbers:
                errors.append(f"第 {row_no} 行：镜号 {number} 重复")
                continue
            seen_numbers.add(number)
            normalized.append(row)
        if errors:
            raise vi.ImportFailure(422, "分镜表校验未通过：" + "；".join(errors[:6]) + (
                f" 等 {len(errors)} 项" if len(errors) > 6 else ""
            ))

        drama_id = episode.drama_id
        chars, props, scenes = await _lookups(session, drama_id, episode.id)
        existing_boards = list(
            await session.scalars(
                select(Storyboard)
                .where(Storyboard.episode_id == episode.id, Storyboard.deleted_at.is_(None))
                .order_by(Storyboard.storyboard_number, Storyboard.id)
            )
        )
        by_number = {b.storyboard_number: b for b in existing_boards}

        snapshots: list[dict[str, object]] = []
        row_results: list[dict[str, object]] = []
        touched_ids: list[int] = []
        created_count = updated_count = unchanged_count = 0
        unmatched_chars_all: set[str] = set()
        unmatched_props_all: set[str] = set()
        unmatched_locations_all: set[str] = set()

        for row in normalized:
            number = int(row["storyboard_number"])
            board = by_number.get(number)
            is_new = board is None
            row_unmatched_chars: list[str] = []
            row_unmatched_props: list[str] = []
            row_unmatched_location: str | None = None

            # 解析角色/道具关联（只在表里提供了非空名称时处理）
            links_specified = {
                "characters": row.get("character_names")
                if isinstance(row.get("character_names"), list) and row.get("character_names")
                else None,
                "props": row.get("prop_names")
                if isinstance(row.get("prop_names"), list) and row.get("prop_names")
                else None,
            }
            matched_char_ids: set[int] = set()
            matched_prop_ids: set[int] = set()
            if links_specified["characters"]:
                for name in links_specified["characters"]:
                    cid = chars.get(normalize_name(name))
                    if cid is None:
                        row_unmatched_chars.append(name)
                    else:
                        matched_char_ids.add(cid)
            if links_specified["props"]:
                for name in links_specified["props"]:
                    pid = props.get(normalize_name(name))
                    if pid is None:
                        row_unmatched_props.append(name)
                    else:
                        matched_prop_ids.add(pid)
            unmatched_chars_all.update(row_unmatched_chars)
            unmatched_props_all.update(row_unmatched_props)

            scene_id: int | None = board.scene_id if board is not None else None
            location = str(row.get("location") or "")
            if location:
                sid = scenes.get(normalize_location(location))
                if sid is None:
                    row_unmatched_location = location
                    unmatched_locations_all.add(location)
                else:
                    scene_id = sid

            if is_new:
                board = Storyboard(
                    episode_id=episode.id,
                    storyboard_number=number,
                    script_scene=row["script_scene"],
                    title=(row["title"] or None),
                    location=(row["location"] or None),
                    time=(row["time"] or None),
                    shot_type=(row["shot_type"] or None),
                    angle=(row["angle"] or None),
                    movement=(row["movement"] or None),
                    description=(row["description"] or ""),
                    result=(row["result"] or None),
                    atmosphere=(row["atmosphere"] or None),
                    image_prompt=(row["image_prompt"] or None),
                    video_prompt=str(row["video_prompt"]),
                    bgm_prompt=(row["bgm_prompt"] or None),
                    sound_effect=(row["sound_effect"] or None),
                    duration=row["duration"] if row["duration"] is not None else 5,
                    scene_id=scene_id,
                    status="pending",
                )
                session.add(board)
                await session.flush()
                by_number[number] = board
                if matched_char_ids:
                    for cid in sorted(matched_char_ids):
                        session.add(StoryboardCharacter(storyboard_id=board.id, character_id=cid))
                if matched_prop_ids:
                    for pid in sorted(matched_prop_ids):
                        session.add(StoryboardProp(storyboard_id=board.id, prop_id=pid))
                await session.flush()
                created_count += 1
                touched_ids.append(board.id)
                row_results.append(
                    {
                        "row": row["row"],
                        "storyboard_id": board.id,
                        "storyboard_number": number,
                        "action": "created",
                        "video_kept": False,
                        "unmatched_characters": row_unmatched_chars,
                        "unmatched_props": row_unmatched_props,
                        "unmatched_location": row_unmatched_location,
                    }
                )
                continue

            # 已有分镜：读取当前关联，判断是否有变化
            current_char_ids = set(
                await session.scalars(
                    select(StoryboardCharacter.character_id).where(
                        StoryboardCharacter.storyboard_id == board.id
                    )
                )
            )
            current_prop_ids = set(
                await session.scalars(
                    select(StoryboardProp.prop_id).where(
                        StoryboardProp.storyboard_id == board.id
                    )
                )
            )
            new_values: dict[str, object] = {}
            for field in TEXT_FIELDS:
                value = str(row.get(field) or "")
                current = getattr(board, field) or ""
                # 空白单元格不覆盖已有内容；新镜号/已有值则正常写入
                if value:
                    new_values[field] = value
                else:
                    new_values[field] = current
            new_duration = row["duration"] if row["duration"] is not None else (board.duration or 5)
            new_scene_id = scene_id
            # 段落列留空时保留原场号；非空才覆盖，与写入逻辑保持一致。
            new_script_scene = (
                row["script_scene"] if row["script_scene"] is not None else board.script_scene
            )
            new_chars = matched_char_ids if matched_char_ids else current_char_ids
            new_props = matched_prop_ids if matched_prop_ids else current_prop_ids

            changes: list[str] = []
            for field, value in new_values.items():
                if (getattr(board, field) or "") != value:
                    changes.append(field)
            if (board.duration or 0) != new_duration:
                changes.append("duration")
            if board.scene_id != new_scene_id:
                changes.append("scene_id")
            if board.script_scene != new_script_scene:
                changes.append("script_scene")
            if current_char_ids != new_chars:
                changes.append("character_ids")
            if current_prop_ids != new_props:
                changes.append("prop_ids")

            if not changes:
                unchanged_count += 1
                row_results.append(
                    {
                        "row": row["row"],
                        "storyboard_id": board.id,
                        "storyboard_number": number,
                        "action": "unchanged",
                        "video_kept": bool(board.video_url),
                        "unmatched_characters": row_unmatched_chars,
                        "unmatched_props": row_unmatched_props,
                        "unmatched_location": row_unmatched_location,
                    }
                )
                continue

            # 覆盖前备份旧文本/时长/场景/关联名称，媒体字段仍在分镜与素材库保持不动
            old_char_names = list(
                await session.scalars(
                    select(Character.name)
                    .join(StoryboardCharacter, StoryboardCharacter.character_id == Character.id)
                    .where(StoryboardCharacter.storyboard_id == board.id)
                )
            )
            old_prop_names = list(
                await session.scalars(
                    select(Prop.name)
                    .join(StoryboardProp, StoryboardProp.prop_id == Prop.id)
                    .where(StoryboardProp.storyboard_id == board.id)
                )
            )
            snapshots.append(
                {
                    "storyboard_id": board.id,
                    "storyboard_number": number,
                    "fields": {field: getattr(board, field) for field in TEXT_FIELDS},
                    "duration": board.duration,
                    "scene_id": board.scene_id,
                    "script_scene": board.script_scene,
                    "character_names": old_char_names,
                    "prop_names": old_prop_names,
                }
            )
            board.script_scene = new_script_scene
            for field in TEXT_FIELDS:
                setattr(board, field, new_values[field])
            board.duration = new_duration
            board.scene_id = new_scene_id
            if current_char_ids != new_chars:
                await session.execute(
                    delete(StoryboardCharacter).where(StoryboardCharacter.storyboard_id == board.id)
                )
                for cid in sorted(new_chars):
                    session.add(StoryboardCharacter(storyboard_id=board.id, character_id=cid))
            if current_prop_ids != new_props:
                await session.execute(
                    delete(StoryboardProp).where(StoryboardProp.storyboard_id == board.id)
                )
                for pid in sorted(new_props):
                    session.add(StoryboardProp(storyboard_id=board.id, prop_id=pid))
            await session.flush()
            updated_count += 1
            touched_ids.append(board.id)
            row_results.append(
                {
                    "row": row["row"],
                    "storyboard_id": board.id,
                    "storyboard_number": number,
                    "action": "updated",
                    "video_kept": bool(board.video_url),
                    "changed_fields": changes,
                    "unmatched_characters": row_unmatched_chars,
                    "unmatched_props": row_unmatched_props,
                    "unmatched_location": row_unmatched_location,
                }
            )

        snapshot_id: int | None = None
        if snapshots:
            snapshot = EpisodeSnapshot(
                episode_id=episode.id,
                drama_id=drama_id,
                snapshot_type="storyboard_import",
                label=f"分镜表导入前自动备份：{filename}"[:200],
                payload=_json.dumps(
                    {"filename": filename, "import_batch_id": batch.id, "boards": snapshots},
                    ensure_ascii=False,
                ),
            )
            session.add(snapshot)
            await session.flush()
            snapshot_id = snapshot.id

        stale = False
        if (created_count or updated_count) and episode.video_url:
            episode.video_stale = True
            stale = True
        await session.flush()

        action = "storyboard_saved" if (created_count or updated_count) else "storyboard_unchanged"
        result: dict[str, object] = {
            "action": action,
            "filename": filename,
            "mode": mode,
            "created": created_count,
            "updated": updated_count,
            "unchanged": unchanged_count,
            "total": len(normalized),
            "rows": row_results,
            "video_stale": stale,
            "snapshot_id": snapshot_id,
            "unmatched_characters": sorted(unmatched_chars_all),
            "unmatched_props": sorted(unmatched_props_all),
            "unmatched_locations": sorted(unmatched_locations_all),
        }
        return await vi._record_success(
            session,
            batch,
            kind="storyboard_sheet",
            filename=filename,
            action=action,
            asset_id=None,
            storyboard_id=touched_ids[0] if touched_ids else None,
            result=result,
        )
    except vi.ImportFailure as exc:
        await vi._record_failure(
            session, batch_id, kind="storyboard_sheet", filename=filename, message=exc.message
        )
        raise vi.HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except vi.HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 未预期错误同样要落失败项，避免批次卡住
        await vi._record_failure(
            session, batch_id, kind="storyboard_sheet", filename=filename,
            message=f"分镜表导入失败：{type(exc).__name__}",
        )
        raise vi.HTTPException(500, "分镜表导入失败，请稍后重试") from exc
