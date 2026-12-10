"""配置域出入参：AI 服务配置、厂商预设、风格预设、应用设置、Agent 绑定。

安全约定：
    - api_key 只在「写入」模型里出现（明文），读模型一律不带该字段，
      只给 api_key_tail（尾 4 位）用于界面确认，杜绝明文/密文回传。
"""

from __future__ import annotations

from pydantic import Field

from app.schemas.common import ORMModel


# ---- AI 服务配置 ----
class AIServiceConfigCreate(ORMModel):
    service_type: str = Field(min_length=1, description="text / image / video")
    provider: str | None = None
    name: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    api_key: str = Field(min_length=1, description="明文，入库前加密")
    model: str | None = None
    endpoint: str | None = None
    query_endpoint: str | None = None
    priority: int = 0
    is_default: bool = False
    is_active: bool = True
    settings: str | None = None


class AIServiceConfigUpdate(ORMModel):
    service_type: str | None = None
    provider: str | None = None
    name: str | None = Field(default=None, min_length=1)
    base_url: str | None = None
    api_key: str | None = Field(default=None, description="留空表示不修改密钥")
    model: str | None = None
    endpoint: str | None = None
    query_endpoint: str | None = None
    priority: int | None = None
    is_default: bool | None = None
    is_active: bool | None = None
    settings: str | None = None


class AIServiceConfigOut(ORMModel):
    id: int
    service_type: str
    provider: str | None
    name: str
    base_url: str
    api_key_tail: str = Field(default="", description="仅尾 4 位，永不返回完整密钥")
    model: str | None
    endpoint: str | None
    query_endpoint: str | None
    priority: int | None
    is_default: bool | None
    is_active: bool | None
    settings: str | None
    created_at: str
    updated_at: str


# ---- 厂商预设 ----
class AIServiceProviderOut(ORMModel):
    id: int
    name: str
    display_name: str | None
    service_type: str
    provider: str
    default_url: str | None
    preset_models: str | None
    description: str | None
    is_active: bool | None


# ---- 风格预设 ----
class StylePresetCreate(ORMModel):
    name: str = Field(min_length=1)
    value: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    description: str | None = None
    sort_order: int = 0
    is_active: bool = True


class StylePresetUpdate(ORMModel):
    name: str | None = None
    value: str | None = None
    prompt: str | None = None
    description: str | None = None
    sort_order: int | None = None
    is_active: bool | None = None


class StylePresetOut(ORMModel):
    id: int
    name: str
    value: str
    prompt: str
    description: str | None
    sort_order: int | None
    is_active: bool | None


# ---- 应用设置 ----
class AppSettingUpdate(ORMModel):
    value: str = Field(min_length=1)


class AppSettingOut(ORMModel):
    key: str
    value: str
    updated_at: str


# ---- Agent 绑定 ----
class AgentBindingUpdate(ORMModel):
    prompt_path: str = Field(min_length=1, description="workspace 相对路径")
    skill_paths: list[str] = Field(default_factory=list, description="workspace 相对路径列表")


class AgentBindingOut(ORMModel):
    agent_type: str
    prompt_path: str
    skill_paths: list[str]
    updated_at: str
