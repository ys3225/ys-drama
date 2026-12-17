"""分镜锚定图解析：把分镜绑定的角色 / 场景 / 道具转成可复用的参考图 asset。

背景（为什么要有这一层）：
    一致性依赖「先生成标准形象图，之后每次生成都把它当参考图喂回去」。
    项目里角色定妆照 / 场景空镜 / 道具白底图都是先生成的资产，但没有外键
    直接挂在 character / scene / prop 上——它们只通过 asset.image_gen_id
    指向生成它的那条 sys_task，而那条 task 上才记着 character_id / scene_id
    / prop_id。本模块负责沿这条链把「实体 → 最新锚定图」反查出来。

    这样分镜生图 / 生视频时，只要调用 resolve_storyboard_assets()，就能自动
    拿到该镜头该用的形象锚点，避免靠提示词文字重新「想象」角色导致每镜一张脸。

调用方：
    - api/v1/tasks.py create_image_task：分镜生图且未显式给参考图时自动注入
    - 也可被生视频链路复用（首帧之外的角色/场景参考）

约束：
    - 只认同 drama_id、type=image、status=completed、local_path 非空、未删除的资产
    - 同一实体生成过多次时取最新（task id 最大）的那张
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import (
    Character,
    CharacterStyling,
    Prop,
    Scene,
    Storyboard,
    StoryboardCharacter,
    StoryboardProp,
)
from app.models.task import Asset, SysTask

# 生图任务成功状态（与 task_runner 保持一致，这里用字面量避免循环依赖）
_STATUS_COMPLETED = "completed"


async def _latest_asset_for_task(
    session: AsyncSession,
    drama_id: int,
    entity_field: str,
    entity_id: int,
) -> int | None:
    """反查某个实体最近一次成功生成的锚定图 asset id。

    Args:
        session: 数据库会话。
        drama_id: 剧集 id，用于隔离，防止跨剧集串图。
        entity_field: sys_task 上的实体列名，只能是 character_id / styling_id /
            scene_id / prop_id 之一（由调用方以受控字面量传入，不接用户数据）。
        entity_id: 实体主键。

    Returns:
        最新锚定图的 asset id；没有可用锚定图时返回 None。
    """
    column = getattr(SysTask, entity_field)
    return await session.scalar(
        select(Asset.id)
        .join(SysTask, Asset.image_gen_id == SysTask.id)
        .where(
            column == entity_id,
            SysTask.type == "image",
            SysTask.status == _STATUS_COMPLETED,
            SysTask.drama_id == drama_id,
            Asset.drama_id == drama_id,
            Asset.type == "image",
            Asset.local_path.is_not(None),
            Asset.local_path != "",
            Asset.deleted_at.is_(None),
        )
        .order_by(SysTask.id.desc(), Asset.id.desc())
        .limit(1)
    )


async def resolve_storyboard_assets(
    session: AsyncSession,
    board: Storyboard,
    drama_id: int,
) -> list[int]:
    """解析一个分镜应当引用的全部锚定图 asset id。

    解析顺序（也是参考图的优先级）：角色造型卡 → 角色默认 → 场景 → 道具。
    造型卡存在时只取造型卡图，不再叠加角色默认图，避免同一人两张图互相干扰。

    Args:
        session: 数据库会话。
        board: 目标分镜行。
        drama_id: 剧集 id。

    Returns:
        去重后的 asset id 列表，可直接作为生成请求的 reference_asset_ids。
    """
    refs: list[int] = []
    seen: set[int] = set()

    def add(asset_id: int | None) -> None:
        if asset_id is not None and asset_id not in seen:
            seen.add(asset_id)
            refs.append(asset_id)

    # 角色：造型卡优先，没有造型卡或造型卡无图时回退到角色默认定妆照
    links = list(
        await session.scalars(
            select(StoryboardCharacter).where(
                StoryboardCharacter.storyboard_id == board.id
            )
        )
    )
    for link in sorted(links, key=lambda row: row.character_id):
        character = await session.get(Character, link.character_id)
        if not character or character.deleted_at or character.drama_id != drama_id:
            continue
        styling_asset = None
        if link.styling_id is not None:
            styling = await session.get(CharacterStyling, link.styling_id)
            if (styling and not styling.deleted_at and styling.drama_id == drama_id
                    and styling.character_id == link.character_id):
                styling_asset = await _latest_asset_for_task(
                    session, drama_id, "styling_id", link.styling_id
                )
            add(styling_asset)
        if styling_asset is None:
            add(
                await _latest_asset_for_task(
                    session, drama_id, "character_id", link.character_id
                )
            )

    # 场景：固定机位空镜，作为所有镜头的背景锚点
    if board.scene_id is not None:
        scene = await session.get(Scene, board.scene_id)
        if scene is not None and not scene.deleted_at:
            add(await _latest_asset_for_task(session, drama_id, "scene_id", board.scene_id))

    # 道具：白底单品图
    prop_links = list(
        await session.scalars(
            select(StoryboardProp).where(StoryboardProp.storyboard_id == board.id)
        )
    )
    for link in sorted(prop_links, key=lambda row: row.prop_id):
        prop = await session.get(Prop, link.prop_id)
        if prop is not None and not prop.deleted_at:
            add(await _latest_asset_for_task(session, drama_id, "prop_id", link.prop_id))

    return refs
