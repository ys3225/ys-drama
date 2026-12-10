"""资产出入参：角色/造型/场景/道具/分镜。"""

from __future__ import annotations

from pydantic import Field

from app.schemas.common import ORMModel


class CharacterCreate(ORMModel):
    drama_id: int
    name: str = Field(min_length=1, max_length=100)
    role: str | None = None
    description: str | None = None
    appearance: str | None = None
    styling: str | None = None
    personality: str | None = None
    sort_order: int | None = None


class CharacterOut(ORMModel):
    id: int
    drama_id: int
    name: str
    role: str | None = None
    description: str | None = None
    appearance: str | None = None
    styling: str | None = None
    final_prompt: str | None = None
    personality: str | None = None
    image_url: str | None = None
    reference_images: str | None = None
    sort_order: int | None = None
    created_at: str
    updated_at: str


class SceneCreate(ORMModel):
    drama_id: int
    episode_id: int | None = None
    location: str = Field(min_length=1)
    time: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    lighting: str | None = None


class SceneOut(ORMModel):
    id: int
    drama_id: int
    episode_id: int | None = None
    location: str
    time: str
    prompt: str
    lighting: str | None = None
    final_prompt: str | None = None
    image_url: str | None = None
    status: str | None = None
    created_at: str
    updated_at: str


class PropCreate(ORMModel):
    drama_id: int
    name: str = Field(min_length=1)
    type: str | None = None
    description: str | None = None
    prompt: str | None = None


class PropOut(ORMModel):
    id: int
    drama_id: int
    name: str
    type: str | None = None
    description: str | None = None
    prompt: str | None = None
    final_prompt: str | None = None
    image_url: str | None = None
    created_at: str
    updated_at: str


class StoryboardCreate(ORMModel):
    episode_id: int
    storyboard_number: int = Field(ge=1)
    scene_id: int | None = None
    title: str | None = None
    location: str | None = None
    time: str | None = None
    shot_type: str | None = None
    angle: str | None = None
    movement: str | None = None
    description: str | None = None
    duration: int = 0
    image_prompt: str | None = None
    video_prompt: str | None = None


class StoryboardOut(ORMModel):
    id: int
    episode_id: int
    storyboard_number: int
    scene_id: int | None = None
    title: str | None = None
    location: str | None = None
    time: str | None = None
    shot_type: str | None = None
    movement: str | None = None
    description: str | None = None
    duration: int | None = None
    image_prompt: str | None = None
    video_prompt: str | None = None
    status: str | None = None
    video_url: str | None = None
    composed_image: str | None = None
    created_at: str
    updated_at: str
