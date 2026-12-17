import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  settingsApi,
  type AgentBinding,
  type AIServiceConfig,
  type AIServiceConfigInput,
  type Provider,
  type StylePreset,
} from '@/api/settings'

export const useSettingsStore = defineStore('settings', () => {
  const locale = ref<'zh' | 'en'>('zh')
  const loading = ref(false)
  const configs = ref<AIServiceConfig[]>([])
  const providers = ref<Provider[]>([])
  const styles = ref<StylePreset[]>([])
  const bindings = ref<AgentBinding[]>([])

  function setLocale(value: 'zh' | 'en'): void {
    locale.value = value
  }

  async function loadAll(): Promise<void> {
    loading.value = true
    try {
      const [c, p, s, b] = await Promise.all([
        settingsApi.listConfigs(),
        settingsApi.listProviders(),
        settingsApi.listStyles(),
        settingsApi.listBindings(),
      ])
      configs.value = c
      providers.value = p
      styles.value = s
      bindings.value = b
    } finally {
      loading.value = false
    }
  }

  async function addConfig(payload: AIServiceConfigInput): Promise<void> {
    await settingsApi.createConfig(payload)
    await loadAll()
  }

  async function editConfig(id: number, payload: Partial<AIServiceConfigInput>): Promise<void> {
    await settingsApi.updateConfig(id, payload)
    await loadAll()
  }

  async function removeConfig(id: number): Promise<void> {
    await settingsApi.deleteConfig(id)
    await loadAll()
  }

  async function addStyle(payload: Omit<StylePreset, 'id'>): Promise<void> {
    await settingsApi.createStyle(payload)
    await loadAll()
  }

  async function editStyle(id: number, payload: Partial<Omit<StylePreset, 'id'>>): Promise<void> {
    await settingsApi.updateStyle(id, payload)
    await loadAll()
  }

  async function removeStyle(id: number): Promise<void> {
    await settingsApi.deleteStyle(id)
    await loadAll()
  }

  async function editBinding(
    agentType: string,
    payload: { prompt_path: string; skill_paths: string[] },
  ): Promise<void> {
    await settingsApi.updateBinding(agentType, payload)
    await loadAll()
  }

  return {
    locale,
    loading,
    configs,
    providers,
    styles,
    bindings,
    setLocale,
    loadAll,
    addConfig,
    editConfig,
    removeConfig,
    addStyle,
    editStyle,
    removeStyle,
    editBinding,
  }
})
