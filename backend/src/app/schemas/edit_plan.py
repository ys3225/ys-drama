"""按分镜 ID 保存剪辑参数，不改写源镜头。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class ShotEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    transition: Literal["auto", "cut", "dissolve"] = "auto"
    speech_start: float | None = Field(default=None, ge=0, le=60)
    trim_start: float = Field(default=0, ge=0, le=3600)
    trim_end: float = Field(default=0, ge=0, le=3600)
    speed: float = Field(default=1, ge=0.65, le=1.5)
    caption: str = Field(default="", max_length=48)
    # 插镜取同一分镜的历史视频末尾，仅替换画面，保留主镜头连续的声音。
    insert_asset_id: PositiveInt | None = None
    insert_zoom: float = Field(default=1, ge=1, le=2.5)
    insert_seconds: float = Field(default=2, ge=0.5, le=10)


class EditPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    preview_only: bool = True
    fade_end: bool = False
    shots: dict[PositiveInt, ShotEdit] = Field(default_factory=dict, max_length=500)
    pitch: dict[str, Annotated[float, Field(ge=0.8, le=1.2)]] = Field(
        default_factory=dict, max_length=100
    )
