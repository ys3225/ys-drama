"""内容域：角色、造型、场景、道具、分镜及关联表。

字段与参考项目 backend/src/db/schema.ts 逐项对应，列名保持 snake_case 不变。
"""

from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class Character(Base, TimestampMixin, SoftDeleteMixin):
    """角色。"""

    __tablename__ = "characters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    appearance: Mapped[str | None] = mapped_column(String, nullable=True)
    styling: Mapped[str | None] = mapped_column(String, nullable=True)
    final_prompt: Mapped[str | None] = mapped_column("final_prompt", String, nullable=True)
    personality: Mapped[str | None] = mapped_column(String, nullable=True)
    image_url: Mapped[str | None] = mapped_column("image_url", String, nullable=True)
    voice_audio_url: Mapped[str | None] = mapped_column("voice_audio_url", String, nullable=True)
    voice_audio_name: Mapped[str | None] = mapped_column("voice_audio_name", String, nullable=True)
    reference_images: Mapped[str | None] = mapped_column("reference_images", String, nullable=True)
    seed_value: Mapped[str | None] = mapped_column("seed_value", String, nullable=True)
    sort_order: Mapped[int | None] = mapped_column("sort_order", Integer, nullable=True)
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)


class CharacterStyling(Base, TimestampMixin, SoftDeleteMixin):
    """角色造型卡（一个角色可有多套造型）。"""

    __tablename__ = "character_stylings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    character_id: Mapped[int] = mapped_column("character_id", Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    styling: Mapped[str | None] = mapped_column(String, nullable=True)
    final_prompt: Mapped[str | None] = mapped_column("final_prompt", String, nullable=True)
    image_url: Mapped[str | None] = mapped_column("image_url", String, nullable=True)
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)
    sort_order: Mapped[int | None] = mapped_column("sort_order", Integer, default=0)


class EpisodeCharacter(Base, TimestampMixin):
    """分集-角色关联（多对多）。"""

    __tablename__ = "episode_characters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    character_id: Mapped[int] = mapped_column("character_id", Integer, nullable=False, index=True)


class EpisodeScene(Base, TimestampMixin):
    """分集-场景关联（多对多）。"""

    __tablename__ = "episode_scenes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    scene_id: Mapped[int] = mapped_column("scene_id", Integer, nullable=False, index=True)


class EpisodeProp(Base, TimestampMixin):
    """分集-道具关联（多对多）。"""

    __tablename__ = "episode_props"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    prop_id: Mapped[int] = mapped_column("prop_id", Integer, nullable=False, index=True)


class Scene(Base, TimestampMixin, SoftDeleteMixin):
    """场景（可属于某集，也可为全剧公共场景）。"""

    __tablename__ = "scenes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    episode_id: Mapped[int | None] = mapped_column("episode_id", Integer, nullable=True, index=True)
    location: Mapped[str] = mapped_column(String, nullable=False)
    time: Mapped[str] = mapped_column(String, nullable=False)
    prompt: Mapped[str] = mapped_column(String, nullable=False)
    lighting: Mapped[str | None] = mapped_column(String, nullable=True)
    final_prompt: Mapped[str | None] = mapped_column("final_prompt", String, nullable=True)
    storyboard_count: Mapped[int | None] = mapped_column("storyboard_count", Integer, default=1)
    image_url: Mapped[str | None] = mapped_column("image_url", String, nullable=True)
    status: Mapped[str | None] = mapped_column(String, default="pending")
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)


class Prop(Base, TimestampMixin, SoftDeleteMixin):
    """道具。"""

    __tablename__ = "props"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    drama_id: Mapped[int] = mapped_column("drama_id", Integer, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt: Mapped[str | None] = mapped_column(String, nullable=True)
    final_prompt: Mapped[str | None] = mapped_column("final_prompt", String, nullable=True)
    image_url: Mapped[str | None] = mapped_column("image_url", String, nullable=True)
    reference_images: Mapped[str | None] = mapped_column("reference_images", String, nullable=True)
    local_path: Mapped[str | None] = mapped_column("local_path", String, nullable=True)


class Storyboard(Base, TimestampMixin, SoftDeleteMixin):
    """分镜：一个分镜对应一个视频生成任务。"""

    __tablename__ = "storyboards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    episode_id: Mapped[int] = mapped_column("episode_id", Integer, nullable=False, index=True)
    scene_id: Mapped[int | None] = mapped_column("scene_id", Integer, nullable=True, index=True)
    script_scene: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storyboard_number: Mapped[int] = mapped_column("storyboard_number", Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    location: Mapped[str | None] = mapped_column(String, nullable=True)
    time: Mapped[str | None] = mapped_column(String, nullable=True)
    shot_type: Mapped[str | None] = mapped_column("shot_type", String, nullable=True)
    angle: Mapped[str | None] = mapped_column(String, nullable=True)
    movement: Mapped[str | None] = mapped_column(String, nullable=True)
    result: Mapped[str | None] = mapped_column(String, nullable=True)
    atmosphere: Mapped[str | None] = mapped_column(String, nullable=True)
    image_prompt: Mapped[str | None] = mapped_column("image_prompt", String, nullable=True)
    video_prompt: Mapped[str | None] = mapped_column("video_prompt", String, nullable=True)
    bgm_prompt: Mapped[str | None] = mapped_column("bgm_prompt", String, nullable=True)
    sound_effect: Mapped[str | None] = mapped_column("sound_effect", String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, default=0)
    composed_image: Mapped[str | None] = mapped_column("composed_image", String, nullable=True)
    first_frame_image: Mapped[str | None] = mapped_column(
        "first_frame_image", String, nullable=True
    )
    last_frame_image: Mapped[str | None] = mapped_column("last_frame_image", String, nullable=True)
    reference_images: Mapped[str | None] = mapped_column("reference_images", String, nullable=True)
    video_url: Mapped[str | None] = mapped_column("video_url", String, nullable=True)
    subtitle_url: Mapped[str | None] = mapped_column("subtitle_url", String, nullable=True)
    composed_video_url: Mapped[str | None] = mapped_column(
        "composed_video_url", String, nullable=True
    )
    status: Mapped[str | None] = mapped_column(String, default="pending")


class StoryboardCharacter(Base):
    """分镜-角色关联（复合主键，可指定造型卡）。"""

    __tablename__ = "storyboard_characters"

    storyboard_id: Mapped[int] = mapped_column(
        "storyboard_id", Integer, primary_key=True, nullable=False
    )
    character_id: Mapped[int] = mapped_column(
        "character_id", Integer, primary_key=True, nullable=False
    )
    styling_id: Mapped[int | None] = mapped_column("styling_id", Integer, nullable=True)


class StoryboardProp(Base):
    """分镜-道具关联（复合主键）。"""

    __tablename__ = "storyboard_props"

    storyboard_id: Mapped[int] = mapped_column(
        "storyboard_id", Integer, primary_key=True, nullable=False
    )
    prop_id: Mapped[int] = mapped_column("prop_id", Integer, primary_key=True, nullable=False)
