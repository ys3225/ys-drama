"""剧集/分集出入参。"""

from __future__ import annotations

from pydantic import Field

from app.schemas.common import ORMModel


class DramaCreate(ORMModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    genre: str | None = None
    style: str = "3d"
    aspect_ratio: str = "16:9"
    total_episodes: int = 1
    tags: str | None = None
    extra_metadata: str | None = None


class DramaUpdate(ORMModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    genre: str | None = None
    style: str | None = None
    aspect_ratio: str | None = None
    total_episodes: int | None = None
    status: str | None = None
    thumbnail: str | None = None
    tags: str | None = None
    extra_metadata: str | None = None


class DramaOut(ORMModel):
    id: int
    title: str
    description: str | None = None
    genre: str | None = None
    style: str | None = None
    aspect_ratio: str | None = None
    total_episodes: int | None = None
    total_duration: int | None = None
    status: str | None = None
    thumbnail: str | None = None
    tags: str | None = None
    extra_metadata: str | None = None
    created_at: str
    updated_at: str


class EpisodeCreate(ORMModel):
    drama_id: int
    episode_number: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    content: str | None = None
    script_content: str | None = None
    description: str | None = None
    duration: int = 0
    resolution: str = "720p"
    image_config_id: int | None = None
    video_config_id: int | None = None


class EpisodeUpdate(ORMModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = None
    script_content: str | None = None
    description: str | None = None
    duration: int | None = None
    status: str | None = None
    video_url: str | None = None
    thumbnail: str | None = None
    resolution: str | None = None
    image_config_id: int | None = None
    video_config_id: int | None = None


class EpisodeOut(ORMModel):
    id: int
    drama_id: int
    episode_number: int
    title: str
    content: str | None = None
    script_content: str | None = None
    description: str | None = None
    duration: int | None = None
    status: str | None = None
    video_url: str | None = None
    thumbnail: str | None = None
    resolution: str | None = None
    image_config_id: int | None = None
    video_config_id: int | None = None
    video_stale: bool = False
    created_at: str
    updated_at: str
