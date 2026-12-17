<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElCard, ElEmpty, ElIcon, ElImage, ElInput, ElMessage, ElMessageBox } from 'element-plus'
import { Loading } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import { useAgentStore } from '@/stores/agent'
import { useTaskStore } from '@/stores/task'
import { addProp, getAssets, type AssetsResult } from '@/api/assets'
import ModelPicker from './ModelPicker.vue'

const props = defineProps<{ episodeId: number }>()
const emit = defineEmits<{ next: [] }>()
const { t } = useI18n()
const store = useDramaStore()
const agent = useAgentStore()
const taskStore = useTaskStore()
const picker = ref<InstanceType<typeof ModelPicker> | null>(null)
const assets = ref<AssetsResult>({ characters: [], scenes: [], props: [] })
const loadingAssets = ref(false)
const assetsFailed = ref(false)
const missingOnly = ref(false)
const visible = computed(() => {
  const show = (item: { image_url: string | null }) => !missingOnly.value || !item.image_url
  return {
    characters: assets.value.characters.filter(show),
    props: assets.value.props.filter(show),
    scenes: assets.value.scenes.filter(show),
  }
})
const propName = ref('')
const propDescription = ref('')
const adding = ref(false)

async function saveProp() {
  adding.value = true
  try {
    await addProp(props.episodeId, propName.value.trim(), propDescription.value.trim())
    propName.value = ''
    propDescription.value = ''
    await loadAssets()
    ElMessage.success(t('studio.saved'))
  } catch {
    // The API interceptor displays the reason. Keep the form available for corrections.
  } finally {
    adding.value = false
  }
}

type TargetKind = 'character' | 'scene' | 'prop'
const TARGET_FIELD: Record<TargetKind, 'character_id' | 'scene_id' | 'prop_id'> = {
  character: 'character_id',
  scene: 'scene_id',
  prop: 'prop_id',
}

/** 某个目标是否已有进行中的生图任务：有就禁用按钮，避免重复计费 */
function busy(kind: TargetKind, id: number): boolean {
  const field = TARGET_FIELD[kind]
  return taskStore.tasks.some(
    (item) => taskStore.isActive(item) && item.type === 'image' && item[field] === id,
  )
}

/** 生图提示词：优先用已合成的 final_prompt，否则退回描述文本 */
function promptFor(kind: TargetKind, row: Record<string, unknown>): string {
  const final = typeof row.final_prompt === 'string' ? row.final_prompt : ''
  if (final) return final
  if (kind === 'character') {
    return [row.name, row.appearance, row.styling].filter(Boolean).join('，')
  }
  if (kind === 'scene') {
    return [row.location, row.time, row.prompt, row.lighting].filter(Boolean).join('，')
  }
  return [row.name, row.description].filter(Boolean).join('，')
}

async function generate(kind: TargetKind, row: Record<string, unknown>) {
  const model = picker.value?.current
  if (!model || !picker.value?.available) {
    ElMessage.warning(t('settings.unavailable'))
    return
  }
  const prompt = promptFor(kind, row)
  if (!prompt.trim()) {
    ElMessage.warning(t('studio.assetsPanel.noPrompt'))
    return
  }
  const id = row.id as number
  if (model.provider !== 'mock') {
    try {
      await ElMessageBox.confirm(t('ui.costImage', { model: model.model }), t('common.tip'), { type: 'warning' })
    } catch { return }
  }
  const created = await taskStore.generateImage({
    prompt,
    [TARGET_FIELD[kind]]: id,
    config_id: model.id,
    config_updated_at: model.updated_at,
  })
  if (!created) {
    ElMessage.error(taskStore.error)
    return
  }
  ElMessage.success(t('studio.assetsPanel.submitted', { id: created.id }))
}

async function loadAssets(): Promise<void> {
  assetsFailed.value = false
  loadingAssets.value = true
  try {
    const ep = await store.getEpisode(props.episodeId)
    assets.value = await getAssets(ep.drama_id)
  } catch {
    assetsFailed.value = true
  } finally {
    loadingAssets.value = false
  }

}

/** 轮询到有结果时刷新资产卡片上的图片 */
const hasActive = computed(() => taskStore.activeCount > 0)

onMounted(() => {
  void loadAssets()
})

watch(
  () => taskStore.tasks.filter(t => t.type === 'image' && taskStore.isActive(t)).length,
  (now, before) => {
    if (now < before) void loadAssets()
  },
)

async function extract(): Promise<void> {
  const ok = await agent.runExtract(props.episodeId)
  if (agent.error) {
    ElMessage.error(agent.error)
    return
  }
  if (!ok) return
  await loadAssets()
  ElMessage.success(t('studio.assetsPanel.extracted'))
}
</script>

<template>
  <div class="studio-panel">
    <div class="panel-header">
      <h2>{{ t('studio.assets') }}</h2>
      <div class="actions">
        <span v-if="hasActive" class="busy-hint">
          <el-icon class="is-loading"><Loading /></el-icon>
          {{ t('studio.assetsPanel.busy', { n: taskStore.activeCount }) }}
        </span>
        <el-button type="primary" :disabled="assetsFailed || loadingAssets" :loading="agent.running" @click="extract">
          {{ agent.running ? t('studio.assetsPanel.extracting') : t('studio.assetsPanel.extract') }}
        </el-button>
        <el-button type="success" @click="emit('next')">
          {{ t('studio.scriptPanel.nextToAssets', { stage: t('studio.storyboard') }) }}
        </el-button>
      </div>
    </div>

    <label><input v-model="missingOnly" type="checkbox"> {{ t('ui.filter') }}</label>
    <div v-if="assetsFailed" role="alert" class="failure">{{ t('ui.failed') }} <el-button @click="loadAssets">{{ t('common.retry') }}</el-button></div>
    <ModelPicker ref="picker" :episode-id="episodeId" kind="image" />
    <el-alert
      v-if="agent.error && agent.stage === 'assets'"
      type="error"
      :title="agent.error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />
    <el-alert
      v-if="taskStore.error"
      type="warning"
      :title="taskStore.error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <el-alert v-if="!loadingAssets && !assets.props.length && agent.stage === 'assets' && !agent.running"
      :title="t('studio.assetsPanel.emptyCheck')" type="warning" :closable="false" show-icon />
    <div v-if="!assetsFailed" v-loading="loadingAssets" class="asset-grid">
      <el-card shadow="never" :header="t('studio.assetsPanel.characters')">
        <div v-if="visible.characters.length" class="cards">
          <div v-for="c in visible.characters" :key="c.id" class="asset-card">
            <div class="asset-media">
              <el-image v-if="c.image_url" :src="c.image_url" fit="contain" class="thumb" :preview-src-list="[c.image_url]" preview-teleported />
              <div v-else class="thumb placeholder">{{ t('studio.assetsPanel.notGenerated') }}</div>
            </div>
            <div class="asset-body">
              <div class="asset-name">{{ c.name }} <span class="tag">{{ c.role }}</span></div>
              <p>{{ c.appearance }}</p>
              <p class="muted">{{ t('studio.assetsPanel.styling', { value: c.styling }) }}</p>
              <el-button
                size="small"
                :disabled="busy('character', c.id)"
                :loading="busy('character', c.id)"
                @click="generate('character', c as unknown as Record<string, unknown>)"
              >
                {{ busy('character', c.id) ? t('studio.assetsPanel.generating') : t('studio.assetsPanel.generate') }}
              </el-button>
            </div>
          </div>
        </div>
        <el-empty v-else :description="t(missingOnly ? 'ui.noShots' : 'studio.assetsPanel.noCharacters')" :image-size="60" />
      </el-card>

      <el-card shadow="never" :header="t('studio.assetsPanel.scenes')">
        <div v-if="visible.scenes.length" class="cards">
          <div v-for="s in visible.scenes" :key="s.id" class="asset-card">
            <div class="asset-media">
              <el-image v-if="s.image_url" :src="s.image_url" fit="contain" class="thumb" :preview-src-list="[s.image_url]" preview-teleported />
              <div v-else class="thumb placeholder">{{ t('studio.assetsPanel.notGenerated') }}</div>
            </div>
            <div class="asset-body">
              <div class="asset-name">{{ s.location }} · {{ s.time }}</div>
              <p>{{ s.prompt }}</p>
              <p class="muted">{{ s.lighting }}</p>
              <el-button
                size="small"
                :disabled="busy('scene', s.id)"
                :loading="busy('scene', s.id)"
                @click="generate('scene', s as unknown as Record<string, unknown>)"
              >
                {{ busy('scene', s.id) ? t('studio.assetsPanel.generating') : t('studio.assetsPanel.generate') }}
              </el-button>
            </div>
          </div>
        </div>
        <el-empty v-else :description="t(missingOnly ? 'ui.noShots' : 'studio.assetsPanel.noScenes')" :image-size="60" />
      </el-card>

      <el-card shadow="never" :header="t('studio.assetsPanel.props')">
        <details class="prop-editor">
          <summary>{{ t('studio.assetsPanel.addProp') }}</summary>
          <el-input v-model="propName" maxlength="100" :placeholder="t('studio.assetsPanel.propName')" />
          <el-input v-model="propDescription" maxlength="2000" type="textarea" :rows="3"
            :placeholder="t('studio.assetsPanel.propDescription')" />
          <el-button size="small" type="primary" :loading="adding" @click="saveProp"
            :disabled="agent.running || !propName.trim() || !propDescription.trim()">{{ t('common.save') }}</el-button>
        </details>
        <div v-if="visible.props.length" class="cards">
          <div v-for="p in visible.props" :key="p.id" class="asset-card">
            <div class="asset-media">
              <el-image v-if="p.image_url" :src="p.image_url" fit="contain" class="thumb" :preview-src-list="[p.image_url]" preview-teleported />
              <div v-else class="thumb placeholder">{{ t('studio.assetsPanel.notGenerated') }}</div>
            </div>
            <div class="asset-body">
              <div class="asset-name">{{ p.name }} <span class="tag">{{ p.type }}</span></div>
              <p>{{ p.description }}</p>
              <el-button
                size="small"
                :disabled="busy('prop', p.id)"
                :loading="busy('prop', p.id)"
                @click="generate('prop', p as unknown as Record<string, unknown>)"
              >
                {{ busy('prop', p.id) ? t('studio.assetsPanel.generating') : t('studio.assetsPanel.generate') }}
              </el-button>
            </div>
          </div>
        </div>
        <el-empty v-else :description="t(missingOnly ? 'ui.noShots' : 'studio.assetsPanel.noProps')" :image-size="60" />
      </el-card>
    </div>

    <div v-if="agent.statusLog.length && agent.stage === 'assets'" class="status-log">
      <span v-for="(line, i) in agent.statusLog" :key="i" class="status-item">{{ line }}</span>
    </div>
  </div>
</template>

<style scoped>
.prop-editor { margin-bottom: 12px; }
.prop-editor summary { cursor: pointer; color: var(--el-color-primary); font-size: 13px; }
.prop-editor > * { margin-bottom: 8px; }
.panel-header { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; margin-bottom: 16px; }
.panel-header h2 { margin: 0; font-size: 20px; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.busy-hint { font-size: 12px; color: var(--color-muted); display: inline-flex; gap: 4px; align-items: center; }
.asset-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 312px), 1fr)); gap: 12px; }
.cards { display: flex; flex-direction: column; gap: 10px; }
.asset-card { display: flex; min-width: 0; box-sizing: border-box; gap: 10px; padding: 8px 10px; border: 1px solid var(--color-border); border-radius: 6px; }
.asset-media { flex: 0 0 clamp(64px, 28%, 96px); min-width: 0; }
.thumb { width: 100%; height: auto; aspect-ratio: 1; border-radius: 4px; display: block; }
.thumb.placeholder { display: flex; align-items: center; justify-content: center; font-size: 12px; color: var(--color-muted); background: var(--color-bg); border: 1px dashed var(--color-border); }
.asset-body { flex: 1; min-width: 0; }
.asset-name { font-weight: 500; margin-bottom: 4px; }
.asset-card p { margin: 2px 0; font-size: 12px; line-height: 1.5; }
.asset-card p.muted { color: var(--color-muted); }
.asset-body :deep(.el-button) { margin-top: 6px; }
.tag { font-size: 11px; color: var(--color-primary); }
.status-log { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.status-item { padding: 2px 8px; background: var(--color-bg); border-radius: 4px; font-size: 12px; }
</style>
