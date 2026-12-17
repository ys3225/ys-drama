<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  ElAlert, ElButton, ElCard, ElDialog, ElForm, ElFormItem, ElInput, ElMessage, ElMessageBox,
  ElInputNumber, ElOption, ElRadioButton, ElRadioGroup, ElSelect, ElSwitch, ElTable, ElTableColumn,
  ElTabPane, ElTabs, ElTag,
} from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useSettingsStore } from '@/stores/settings'
import { settingsApi } from '@/api/settings'
import type { AgentBinding, AIServiceConfigInput, AppSetting, StylePreset } from '@/api/settings'

const { t, locale, setLocale } = useI18n()
const settings = useSettingsStore()
const route = useRoute()
const activeTab = ref('configs')

// 侧边栏入口可带 ?tab=configs / ?tab=storage 定位到对应设置页
const appSettings = ref<AppSetting[]>([])
const appLoading = ref(false)
const editingAppKey = ref<string | null>(null)
const appDraft = ref('')

async function loadAppSettings(): Promise<void> {
  appLoading.value = true
  try {
    appSettings.value = await settingsApi.listAppSettings()
  } catch {
    appSettings.value = []
  } finally {
    appLoading.value = false
  }
}

function editApp(row: unknown): void {
  const item = row as AppSetting
  editingAppKey.value = item.key
  appDraft.value = item.value
}

async function saveApp(row: unknown): Promise<void> {
  const item = row as AppSetting
  if (editingAppKey.value !== item.key) return
  await settingsApi.setAppSetting(item.key, appDraft.value)
  item.value = appDraft.value
  editingAppKey.value = null
  ElMessage.success(t('settings.storageUpdated'))
}

const styleDialog = ref(false)
const editingStyleId = ref<number | null>(null)
const savingStyle = ref(false)
const styleForm = reactive<Omit<StylePreset, 'id' | 'is_active'> & { is_active: boolean }>({
  name: '', value: '', prompt: '', description: '', sort_order: 0, is_active: true,
})

function openCreateStyle(): void {
  editingStyleId.value = null
  Object.assign(styleForm, {
    name: '', value: '', prompt: '', description: '',
    sort_order: settings.styles.length ? Math.max(...settings.styles.map(item => item.sort_order ?? 0)) + 1 : 0,
    is_active: true,
  })
  styleDialog.value = true
}

function openEditStyle(id: number): void {
  const row = settings.styles.find(style => style.id === id)
  if (!row) return
  editingStyleId.value = row.id
  Object.assign(styleForm, {
    name: row.name,
    value: row.value,
    prompt: row.prompt,
    description: row.description ?? '',
    sort_order: row.sort_order ?? 0,
    is_active: row.is_active ?? true,
  })
  styleDialog.value = true
}

async function submitStyle(): Promise<void> {
  if (savingStyle.value) return
  if (!styleForm.name.trim() || !styleForm.value.trim() || !styleForm.prompt.trim()) {
    ElMessage.warning(t('settings.styleRequired'))
    return
  }
  savingStyle.value = true
  try {
    const payload = {
      ...styleForm,
      name: styleForm.name.trim(),
      value: styleForm.value.trim(),
      prompt: styleForm.prompt.trim(),
      description: styleForm.description?.trim() || null,
    }
    if (editingStyleId.value === null) {
      await settings.addStyle(payload)
      ElMessage.success(t('settings.styleAdded'))
    } else {
      await settings.editStyle(editingStyleId.value, payload)
      ElMessage.success(t('settings.styleUpdated'))
    }
    styleDialog.value = false
  } catch {
    // Keep the form open so the user can correct or retry the request.
  } finally {
    savingStyle.value = false
  }
}

async function removeStyle(id: number): Promise<void> {
  try {
    await ElMessageBox.confirm(t('settings.styleDeleteConfirm'), t('common.tip'), { type: 'warning' })
    await settings.removeStyle(id)
    ElMessage.success(t('home.deleted'))
  } catch {
    // Cancellation or API failure leaves the style list intact.
  }
}

const configDialog = ref(false)
const editingId = ref<number | null>(null)
// 视频模型的厂商参数走这个 JSON 透传到适配器（resolution / ratio / duration 等，各模型支持的档位不同）
const extraParamsPlaceholder = '{"resolution": "480p", "ratio": "16:9", "duration": 4}'
// 各厂商默认 OpenAI 兼容端点；切换厂商时预填，仍可在输入框手动改
const PROVIDER_BASE_URL: Record<string, string> = {
  ark: 'https://ark.cn-beijing.volces.com/api/v3',
  zhipu: 'https://open.bigmodel.cn/api/paas/v4',
  mock: 'https://mock.invalid',
}

const configForm = reactive<AIServiceConfigInput>({
  service_type: 'text',
  provider: 'ark',
  name: '',
  base_url: PROVIDER_BASE_URL.ark,
  api_key: '',
  model: '',
})

const isMock = computed(() => configForm.service_type !== 'text' && configForm.provider === 'mock')

function changeProvider(provider: string) {
  configForm.api_key = ''
  configForm.model = provider === 'mock' ? 'mock-' + configForm.service_type : ''
  configForm.base_url = PROVIDER_BASE_URL[provider] ?? PROVIDER_BASE_URL.ark
}

function changeType(value: string) {
  configForm.provider = value === 'video' ? 'mock' : 'ark'
  changeProvider(configForm.provider)
}

onMounted(() => {
  const tab = route.query.tab
  if (typeof tab === 'string' && ['configs', 'styles', 'bindings', 'storage'].includes(tab)) {
    activeTab.value = tab
  }
  void settings.loadAll()
  void loadAppSettings()
})

function onLocaleChange(value: unknown): void {
  if (value !== 'zh' && value !== 'en') return
  setLocale(value)
  settings.setLocale(value)
}

function openCreate(): void {
  editingId.value = null
  Object.assign(configForm, {
    service_type: 'text',
    provider: 'ark',
    name: '',
    base_url: PROVIDER_BASE_URL.ark,
    api_key: '',
    model: '',
    // 新建即设为默认：否则同类型的旧配置会继续被选中，用户以为新配置没生效
    is_default: true,
    is_active: true,
    settings: '',
  })
  configDialog.value = true
}

function openEdit(id: number): void {
  const row = settings.configs.find(config => config.id === id)
  if (!row) return
  editingId.value = row.id
  Object.assign(configForm, {
    service_type: row.service_type,
    provider: row.provider ?? 'ark',
    name: row.name,
    base_url: row.base_url,
    api_key: '',
    model: row.model ?? '',
    is_default: row.is_default ?? false,
    is_active: row.is_active ?? true,
    settings: row.settings ?? '',
  })
  configDialog.value = true
}

const savingConfig = ref(false)
async function submitConfig() {
  if (savingConfig.value) return
  savingConfig.value = true
  try {
    await saveConfig()
  } catch {
    // Keep input available when the API reports a failure.
  } finally {
    savingConfig.value = false
  }
}
async function saveConfig(): Promise<void> {
  const payload: AIServiceConfigInput = { ...configForm }
  if (!payload.api_key) {
    delete payload.api_key
  }
  if (payload.settings) {
    try {
      const extra = JSON.parse(payload.settings)
      if (!extra || typeof extra !== 'object' || Array.isArray(extra)) throw new Error()
    } catch {
      ElMessage.warning(t('settings.badJson'))
      return
    }
  }
  if (editingId.value === null) {
    await settings.addConfig(payload)
    ElMessage.success(t('settings.configAdded'))
  } else {
    await settings.editConfig(editingId.value, payload)
    ElMessage.success(t('settings.configUpdated'))
  }
  configDialog.value = false
}

async function removeConfig(id: number): Promise<void> {
  try {
    await ElMessageBox.confirm(t('settings.configDeleteConfirm'), t('common.tip'), {
      type: 'warning',
    })
  } catch {
    return // 用户取消删除
  }
  await settings.removeConfig(id)
  ElMessage.success(t('home.deleted'))
}

async function saveBinding(row: AgentBinding): Promise<void> {
  await settings.editBinding(row.agent_type, {
    prompt_path: row.prompt_path,
    skill_paths: row.skill_paths,
  })
  ElMessage.success(t('settings.bindingSaved'))
}
</script>

<template>
  <div class="page">
    <header class="page-header">
      <div>
        <h1>{{ t('settings.title') }}</h1>
        <p class="page-subtitle">{{ t('settings.subtitle') }}</p>
      </div>
      <el-button @click="$router.push('/')">{{ t('nav.home') }}</el-button>
    </header>

    <el-card shadow="never">
      <el-form label-position="left" label-width="120px">
        <el-form-item :label="t('settings.language')">
          <el-radio-group :model-value="locale" @update:model-value="onLocaleChange">
            <el-radio-button value="zh">中文</el-radio-button>
            <el-radio-button value="en">English</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card shadow="never" style="margin-top: 16px" v-loading="settings.loading">
      <el-tabs v-model="activeTab">
        <el-tab-pane :label="t('settings.configTab')" name="configs">
          <div class="tab-actions">
            <el-button type="primary" size="small" @click="openCreate">{{ t('settings.addConfig') }}</el-button>
          </div>
          <el-table :data="settings.configs" size="small" border>
            <el-table-column prop="service_type" :label="t('settings.type')" width="90" />
            <el-table-column prop="name" :label="t('settings.name')" min-width="140" />
            <el-table-column prop="provider" :label="t('settings.provider')" width="120" />
            <el-table-column prop="model" :label="t('settings.model')" min-width="160" />
            <el-table-column prop="base_url" label="Base URL" min-width="220" show-overflow-tooltip />
            <el-table-column label="API Key" width="110">
              <template #default="{ row }">
                <span class="key-tail">••••{{ row.api_key_tail }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('settings.defaultLabel')" width="110">
              <template #default="{ row }">
                <el-tag v-if="row.is_default" size="small" type="success">{{ t('settings.isDefault') }}</el-tag>
                <el-tag v-else-if="row.is_active === false" size="small" type="info">{{ t('settings.disabled') }}</el-tag>
                <span v-else class="muted">—</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('settings.operation')" width="140" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openEdit(row.id)">{{ t('common.edit') }}</el-button>
                <el-button link type="danger" size="small" @click="removeConfig(row.id)">{{ t('common.delete') }}</el-button>
              </template>
            </el-table-column>
          </el-table>
          <p class="hint">{{ t('settings.keyHint') }}</p>
        </el-tab-pane>

        <el-tab-pane :label="t('settings.stylesTab')" name="styles">
          <div class="tab-actions">
            <el-button type="primary" size="small" @click="openCreateStyle">{{ t('settings.addStyle') }}</el-button>
          </div>
          <el-table :data="settings.styles" size="small" border>
            <el-table-column prop="name" :label="t('settings.name')" width="140" />
            <el-table-column prop="value" :label="t('settings.valueLabel')" width="120" />
            <el-table-column prop="prompt" :label="t('settings.promptLabel')" min-width="300" show-overflow-tooltip />
            <el-table-column prop="description" :label="t('settings.description')" min-width="160" show-overflow-tooltip />
            <el-table-column :label="t('settings.enabledLabel')" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="row.is_active === false ? 'info' : 'success'">
                  {{ t(row.is_active === false ? 'settings.disabled' : 'settings.active') }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column :label="t('settings.operation')" width="130" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openEditStyle(row.id)">{{ t('common.edit') }}</el-button>
                <el-button link type="danger" size="small" @click="removeStyle(row.id)">{{ t('common.delete') }}</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane :label="t('settings.bindingsTab')" name="bindings">
          <div
            v-for="row in settings.bindings"
            :key="row.agent_type"
            class="binding-card"
          >
            <div class="binding-title">{{ row.agent_type }}</div>
            <el-form label-position="top" size="small">
              <el-form-item :label="t('settings.promptPath')">
                <el-input v-model="row.prompt_path" />
              </el-form-item>
              <el-form-item :label="t('settings.skillPaths')">
                <el-input
                  :model-value="row.skill_paths.join('\n')"
                  type="textarea"
                  :rows="3"
                  @update:model-value="(v: string) => (row.skill_paths = v.split('\n').filter(Boolean))"
                />
              </el-form-item>
            </el-form>
            <el-button size="small" type="primary" @click="saveBinding(row)">{{ t('common.save') }}</el-button>
          </div>
          <p class="hint">{{ t('settings.bindingHint') }}</p>
        </el-tab-pane>

        <el-tab-pane :label="t('settings.storageTab')" name="storage">
          <p class="hint">{{ t('feature.storageHint') }}</p>
          <el-table :data="appSettings" size="small" border v-loading="appLoading" style="margin-top: 10px">
            <el-table-column prop="key" :label="t('feature.storageKey')" min-width="220" />
            <el-table-column :label="t('feature.storageValue')" min-width="260">
              <template #default="{ row }">
                <template v-if="editingAppKey === row.key">
                  <el-input v-model="appDraft" size="small" @keyup.enter="saveApp(row)" />
                </template>
                <span v-else class="muted">{{ row.value || t('feature.emptyValue') }}</span>
              </template>
            </el-table-column>
            <el-table-column :label="t('settings.operation')" width="130" fixed="right">
              <template #default="{ row }">
                <el-button v-if="editingAppKey === row.key" link type="primary" size="small" @click="saveApp(row)">
                  {{ t('common.save') }}
                </el-button>
                <el-button v-else link type="primary" size="small" @click="editApp(row)">
                  {{ t('feature.editValue') }}
                </el-button>
              </template>
            </el-table-column>
            <template #empty>{{ t('feature.noAppSetting') }}</template>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </el-card>

    <el-dialog
      v-model="configDialog"
      :title="editingId === null ? t('settings.addConfig') : t('settings.editConfig')"
      width="520px"
    >
      <el-form label-position="left" label-width="100px">
        <el-form-item :label="t('settings.type')">
          <el-select v-model="configForm.service_type" :disabled="editingId !== null" @change="changeType">
            <el-option :label="t('settings.serviceText')" value="text" />
            <el-option :label="t('settings.serviceImage')" value="image" />
            <el-option :label="t('settings.serviceVideo')" value="video" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('settings.name')">
          <el-input v-model="configForm.name" :placeholder="t('settings.namePlaceholder')" />
        </el-form-item>
        <el-form-item :label="t('settings.provider')">
          <el-input v-if="configForm.service_type === 'text'" v-model="configForm.provider" />
          <el-select v-else v-model="configForm.provider" @change="changeProvider">
            <el-option value="mock" :label="t('settings.mock')" />
            <el-option value="ark" label="Ark" />
            <el-option value="zhipu" label="智谱 BigModel" />
          </el-select>
        </el-form-item>
        <el-alert v-if="isMock" :title="t('settings.mockHint')" :closable="false" type="info" />
        <el-form-item v-else label="Base URL">
          <el-input v-model="configForm.base_url" />
        </el-form-item>
        <el-form-item :label="t('settings.model')">
          <el-input v-model="configForm.model" :placeholder="t('settings.modelPlaceholder')" />
        </el-form-item>
        <el-form-item v-if="!isMock" label="API Key">
          <el-input
            v-model="configForm.api_key"
            type="password"
            show-password
            :placeholder="
              editingId === null
                ? t('settings.keyPlaceholderNew')
                : t('settings.keyPlaceholderEdit')
            "
          />
        </el-form-item>
        <el-form-item :label="t('settings.extraJson')">
          <el-input
            v-model="configForm.settings"
            type="textarea"
            :rows="2"
            :placeholder="extraParamsPlaceholder"
          />
        </el-form-item>
        <el-form-item :label="t('settings.defaultLabel')">
          <el-switch v-model="configForm.is_default" />
          <span class="switch-hint">{{ t('settings.defaultHint') }}</span>
        </el-form-item>
        <el-form-item :label="t('settings.enabledLabel')">
          <el-switch v-model="configForm.is_active" />
        </el-form-item>
      </el-form>
      <template #footer>
        <span v-if="editingId !== null" class="muted">{{ t('ui.config') }}</span>
        <el-button :disabled="savingConfig" @click="configDialog = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="savingConfig" @click="submitConfig">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="styleDialog"
      :title="editingStyleId === null ? t('settings.addStyle') : t('settings.editStyle')"
      width="min(620px, 94vw)"
      :close-on-click-modal="!savingStyle"
      :show-close="!savingStyle"
      :close-on-press-escape="!savingStyle"
    >
      <el-form label-position="top" :disabled="savingStyle" @submit.prevent>
        <div class="style-fields">
          <el-form-item :label="t('settings.name')">
            <el-input v-model="styleForm.name" maxlength="80" />
          </el-form-item>
          <el-form-item :label="t('settings.valueLabel')">
            <el-input v-model="styleForm.value" maxlength="80" />
          </el-form-item>
          <el-form-item :label="t('settings.sortOrder')">
            <el-input-number v-model="styleForm.sort_order" :min="0" :max="9999" />
          </el-form-item>
        </div>
        <el-form-item :label="t('settings.description')">
          <el-input v-model="styleForm.description" maxlength="500" />
        </el-form-item>
        <el-form-item :label="t('settings.promptLabel')">
          <el-input v-model="styleForm.prompt" type="textarea" :rows="5" maxlength="4000" />
        </el-form-item>
        <el-form-item :label="t('settings.enabledLabel')">
          <el-switch v-model="styleForm.is_active" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="savingStyle" @click="styleDialog = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="savingStyle" @click="submitStyle">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.tab-actions { display: flex; justify-content: flex-end; margin-bottom: 12px; }
.hint { color: var(--color-muted); font-size: 12px; margin: 10px 0 0; }
.key-tail { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; color: var(--color-muted); }
.switch-hint { margin-left: 10px; color: var(--color-muted); font-size: 12px; }
.muted { color: var(--color-muted); }
.binding-card { padding: 12px 0; border-bottom: 1px solid var(--color-border); }
.binding-card:last-of-type { border-bottom: none; }
.binding-title { font-weight: 500; margin-bottom: 8px; }
.style-fields { display:grid; grid-template-columns:1fr 1fr 130px; gap:12px; }
@media(max-width:560px) { .style-fields { grid-template-columns:1fr; gap:0; } }
</style>
