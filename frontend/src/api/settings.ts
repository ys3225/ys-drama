import request from './request'

export interface AIServiceConfig {
  id: number
  service_type: 'text' | 'image' | 'video'
  provider: string | null
  name: string
  base_url: string
  api_key_tail: string
  model: string | null
  endpoint: string | null
  query_endpoint: string | null
  priority: number | null
  is_default: boolean | null
  is_active: boolean | null
  settings: string | null
  created_at: string
  updated_at: string
}

export interface AIServiceConfigInput {
  service_type: 'text' | 'image' | 'video'
  provider?: string
  name: string
  base_url: string
  api_key?: string
  model?: string
  endpoint?: string
  query_endpoint?: string
  priority?: number
  is_default?: boolean
  is_active?: boolean
  settings?: string
}

export interface Provider {
  id: number
  name: string
  display_name: string | null
  service_type: string
  provider: string
  default_url: string | null
  preset_models: string | null
  description: string | null
  is_active: boolean | null
}

export interface StylePreset {
  id: number
  name: string
  value: string
  prompt: string
  description: string | null
  sort_order: number | null
  is_active: boolean | null
}

export interface AgentBinding {
  agent_type: string
  prompt_path: string
  skill_paths: string[]
  updated_at: string
}

export interface AppSetting {
  key: string
  value: string
  updated_at: string
}

export const settingsApi = {
  listConfigs: (serviceType?: string) =>
    request.get<unknown, AIServiceConfig[]>('/settings/configs', {
      params: serviceType ? { service_type: serviceType } : {},
    }),
  createConfig: (payload: AIServiceConfigInput) =>
    request.post<unknown, AIServiceConfig>('/settings/configs', payload),
  updateConfig: (id: number, payload: Partial<AIServiceConfigInput>) =>
    request.put<unknown, AIServiceConfig>(`/settings/configs/${id}`, payload),
  deleteConfig: (id: number) =>
    request.delete<unknown, { id: number }>(`/settings/configs/${id}`),

  listProviders: () => request.get<unknown, Provider[]>('/settings/providers'),
  listStyles: () => request.get<unknown, StylePreset[]>('/settings/styles'),
  createStyle: (payload: Omit<StylePreset, 'id'>) =>
    request.post<unknown, StylePreset>('/settings/styles', payload),
  updateStyle: (id: number, payload: Partial<Omit<StylePreset, 'id'>>) =>
    request.put<unknown, StylePreset>(`/settings/styles/${id}`, payload),
  deleteStyle: (id: number) =>
    request.delete<unknown, { id: number }>(`/settings/styles/${id}`),

  listBindings: () => request.get<unknown, AgentBinding[]>('/settings/bindings'),
  updateBinding: (agentType: string, payload: { prompt_path: string; skill_paths: string[] }) =>
    request.put<unknown, AgentBinding>(`/settings/bindings/${agentType}`, payload),

  listAppSettings: () => request.get<unknown, AppSetting[]>('/settings/app'),
  setAppSetting: (key: string, value: string) =>
    request.put<unknown, AppSetting>(`/settings/app/${key}`, { value }),
}
