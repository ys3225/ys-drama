<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElButton, ElOption, ElSelect, ElTag } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { settingsApi, type AIServiceConfig } from '@/api/settings'
import { useDramaStore } from '@/stores/drama'

const props = defineProps<{ episodeId: number; kind: 'video' | 'image' }>()
const store = useDramaStore()
const { t } = useI18n()
const choices = ref<AIServiceConfig[]>([])
const ready = ref(false)
const saving = ref(false)
const field = computed(() => props.kind === 'video' ? 'video_config_id' : 'image_config_id')
const selected = computed(() => store.currentEpisode?.[field.value] ?? 0)
const current = computed(() => selected.value
  ? choices.value.find(c => c.id === selected.value)
  : choices.value[0])
const available = computed(() => ready.value && !saving.value && !!current.value &&
  store.currentEpisode?.id === props.episodeId)

const failed = ref(false)
onMounted(load)
async function load() {
  failed.value = false
  try {
    const configs = await settingsApi.listConfigs(props.kind)
    choices.value = configs.filter(c => c.is_active).sort((a, b) =>
    Number(b.is_default) - Number(a.is_default) || (b.priority ?? 0) - (a.priority ?? 0) || a.id - b.id)
    ready.value = true
  } catch {
    failed.value = true
  }
}
async function select(id: number) {
  saving.value = true
  try {
    await store.updateEpisode(props.episodeId, { [field.value]: id || null })
  } catch {
    // The selection stays on the last saved configuration.
  } finally {
    saving.value = false
  }
}
defineExpose({ current, available })
</script>

<template>
  <div class="model-picker">
    <span>{{ t('settings.choose') }}</span>
    <el-button v-if="failed" @click="load">{{ t('common.retry') }}</el-button>
    <el-select :model-value="selected" :disabled="!ready || saving" @change="select" style="width:min(100%,260px)">
      <el-option :value="0" :label="t('settings.auto') + (choices[0] ? ' · ' + choices[0].name : '')" />
      <el-option v-for="c in choices" :key="c.id" :value="c.id" :label="c.name + ' · ' + c.model" />
    </el-select>
    <el-tag v-if="current?.provider === 'mock'" type="warning">{{ t('settings.mock') }}</el-tag>
    <span v-else-if="current">{{ current.provider }} / {{ current.model }}</span>
    <el-button v-else-if="ready" link type="warning" @click="$router.push('/settings')">
      {{ t('settings.unavailable') }} · {{ t('nav.settings') }}
    </el-button>
  </div>
</template>

<style scoped>
.model-picker { display: flex; width: 100%; min-width: 0; box-sizing: border-box; gap: 10px; align-items: center; flex-wrap: wrap; margin: 8px 0 16px; font-size: 13px; color: var(--color-muted); }
.model-picker > span { min-width: 0; overflow-wrap: anywhere; }
.model-picker :deep(.el-select) { flex: 1 1 180px; min-width: 0; max-width: 100%; }
.model-picker :deep(.el-button) { flex: 1 1 100%; min-width: 0; max-width: 100%; height: auto; white-space: normal; text-align: left; }
.model-picker :deep(.el-tag) { max-width: 100%; }
</style>
