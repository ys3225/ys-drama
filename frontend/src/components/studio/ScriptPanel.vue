<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import {
  ElAlert, ElButton, ElDialog, ElInput, ElMessage, ElMessageBox, ElPagination, ElTable, ElTableColumn,
} from 'element-plus'
import { getScriptVersion, listScriptVersions, type ScriptVersion } from '@/api/scriptVersions'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import { useAgentStore } from '@/stores/agent'

const props = defineProps<{ episodeId: number }>()
const emit = defineEmits<{ next: [] }>()
const { t } = useI18n()
const store = useDramaStore()
const agent = useAgentStore()

const novel = ref('')
const script = ref('')
const savedNovel = ref('')
const savedScript = ref('')
const saving = ref(false)
const focus = ref(false)
const saveFailed = ref(false)
const ready = ref(false)
const historyOpen = ref(false)
const versions = ref<ScriptVersion[]>([])
const page = ref(1)
const total = ref(0)
const preview = ref('')
const selected = ref<number | null>(null)
const dirty = computed(() => script.value !== savedScript.value || novel.value !== savedNovel.value)
const busy = computed(() => saving.value || agent.running || !ready.value)
const current = computed(() => agent.activeEpisodeId === props.episodeId && agent.stage === 'script')
let loadId = 0

async function confirm(message: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, t('common.tip'), { type: 'warning' })
    return true
  } catch {
    return false
  }
}

async function canLeave(): Promise<boolean> {
  if (saving.value) return false
  return !dirty.value || confirm(t('studio.scriptPanel.discardConfirm'))
}

function beforeUnload(event: BeforeUnloadEvent): void {
  if (!dirty.value && !saving.value) return
  event.preventDefault()
  event.returnValue = true
}

defineExpose({ canLeave })
onBeforeRouteLeave(canLeave)
onBeforeRouteUpdate(canLeave)
onMounted(() => window.addEventListener('beforeunload', beforeUnload))
onUnmounted(() => {
  ++loadId
  window.removeEventListener('beforeunload', beforeUnload)
})

watch(
  () => props.episodeId,
  async (id) => {
    const requestId = ++loadId
    ready.value = false
    novel.value = savedNovel.value = ''
    script.value = savedScript.value = ''
    historyOpen.value = false
    const ep = store.currentEpisode?.id === id ? store.currentEpisode : await store.getEpisode(id)
    if (requestId !== loadId) return
    novel.value = savedNovel.value = ep.content ?? ''
    script.value = savedScript.value = ep.script_content ?? ''
    ready.value = true
  },
  { immediate: true },
)

async function saveNovel(): Promise<void> {
  saveFailed.value = false
  saving.value = true
  try {
    const ep = await store.saveContent(props.episodeId, novel.value)
    savedNovel.value = ep.content ?? ''
    ElMessage.success(t('studio.scriptPanel.novelSaved'))
  } catch {
    saveFailed.value = true
  } finally {
    saving.value = false
  }
}

async function saveScript(text: string): Promise<void> {
  if (!text.trim()) return
  saveFailed.value = false
  saving.value = true
  try {
    const ep = await store.saveScript(props.episodeId, text)
    script.value = savedScript.value = ep.script_content ?? ''
    historyOpen.value = false
    ElMessage.success(t('studio.saved'))
  } catch {
    saveFailed.value = true
  } finally {
    saving.value = false
  }
}

async function rewrite(): Promise<void> {
  if (!novel.value.trim()) {
    ElMessage.warning(t('studio.scriptPanel.novelRequired'))
    return
  }
  if (script.value || savedScript.value) {
    if (!(await confirm(t('studio.scriptPanel.rewriteConfirm')))) return
  }
  const id = props.episodeId
  const requestId = loadId
  saveFailed.value = false
  saving.value = true
  try {
    const saved = await store.saveContent(id, novel.value)
    if (requestId !== loadId) return
    savedNovel.value = saved.content ?? ''
    const ok = await agent.runRewrite(id)
    if (!ok || requestId !== loadId) return
    // 最终 SSE 文本可能仅含模型的保存说明。正文由 save_script 写入后重新读取。
    const ep = await store.getEpisode(id)
    if (requestId !== loadId) return
    script.value = savedScript.value = ep.script_content ?? ''
    ElMessage.success(t('studio.scriptPanel.rewritten'))
  } catch {
    saveFailed.value = true
  } finally {
    saving.value = false
  }
}

async function showHistory(nextPage = 1): Promise<void> {
  const requestId = loadId
  page.value = nextPage
  preview.value = ''
  selected.value = null
  versions.value = []
  const result = await listScriptVersions(props.episodeId, nextPage)
  if (requestId !== loadId || page.value !== nextPage) return
  total.value = result.total
  versions.value = result.items
  historyOpen.value = true
}

async function showVersion(version: ScriptVersion): Promise<void> {
  const requestId = loadId
  selected.value = version.id
  preview.value = ''
  const result = await getScriptVersion(props.episodeId, version.id)
  if (requestId === loadId && selected.value === result.id) preview.value = result.script_content
}

async function restore(): Promise<void> {
  if (await confirm(t('studio.scriptPanel.restoreConfirm'))) await saveScript(preview.value)
}
</script>

<template>
  <div class="studio-panel">
    <div class="panel-header">
      <div>
        <h2>{{ t('studio.script') }}
          <small class="pill" role="status">{{ t(saving ? 'ui.saving' : saveFailed ? 'ui.saveFailed' : dirty ? 'ui.dirty' : ready ? 'ui.save' : 'common.loading') }}</small>
        </h2>
        <p class="panel-hint">{{ t('studio.scriptPanel.hint') }}</p>
      </div>
      <div class="panel-actions">
        <el-button @click="focus = !focus">{{ t(focus ? 'ui.both' : 'ui.scriptOnly') }}</el-button>
        <el-button
          type="primary"
          :loading="current && agent.running"
          :disabled="busy"
          @click="rewrite"
        >
          {{ current && agent.running ? t('studio.scriptPanel.rewriting') : t('studio.scriptPanel.rewrite') }}
        </el-button>
        <el-button v-if="current && agent.running" @click="agent.cancel()">
          {{ t('common.cancel') }}
        </el-button>
        <el-button :disabled="busy || !script.trim()" @click="saveScript(script)">
          {{ t('studio.save') }}
        </el-button>
        <el-button :disabled="busy" @click="showHistory()">
          {{ t('studio.scriptPanel.history') }}
        </el-button>
        <el-button type="success" :disabled="busy" @click="emit('next')">
          {{ t('studio.scriptPanel.nextToAssets', { stage: t('studio.assets') }) }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="current && agent.error"
      type="error"
      :title="agent.error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <div class="script-columns" :class="{ focus }">
      <div v-show="!focus" class="col">
        <div class="col-head">
          <span>{{ t('studio.scriptPanel.novelTitle') }}</span>
          <el-button link size="small" :disabled="busy" @click="saveNovel">
            {{ t('studio.scriptPanel.saveNovel') }}
          </el-button>
        </div>
        <el-input
          v-model="novel"
          type="textarea"
          :rows="16"
          :placeholder="t('studio.scriptPanel.novelPlaceholder')"
          resize="none"
          :disabled="busy"
        />
      </div>
      <div class="col">
        <div class="col-head">
          <span>{{ t('studio.scriptPanel.scriptTitle') }}</span>
          <span v-if="current && agent.running" class="streaming">{{ t('studio.scriptPanel.generating') }}</span>
        </div>
        <el-input
          v-model="script"
          type="textarea"
          :rows="16"
          :placeholder="t('studio.scriptPanel.scriptPlaceholder')"
          resize="none"
          :disabled="busy"
        />
      </div>
    </div>

    <div v-if="current && agent.statusLog.length" class="status-log">
      <span v-for="(line, i) in agent.statusLog" :key="i" class="status-item">{{ line }}</span>
    </div>
    <el-dialog v-model="historyOpen" :title="t('studio.scriptPanel.history')" width="min(680px, 94vw)">
      <el-table :data="versions" max-height="240" :show-header="false"
        highlight-current-row @row-click="showVersion">
        <el-table-column width="190">
          <template #default="{ row }">{{ new Date(row.created_at).toLocaleString() }}</template>
        </el-table-column>
        <el-table-column prop="label" show-overflow-tooltip />
      </el-table>
      <el-pagination v-if="total > 20" :current-page="page" :total="total" :page-size="20"
        layout="prev, pager, next" @current-change="showHistory" />
      <el-input v-if="preview" type="textarea" :rows="8" readonly :model-value="preview" />
      <template #footer>
        <el-button :disabled="saving" @click="historyOpen = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :disabled="busy || !preview.trim()" @click="restore">
          {{ t('studio.scriptPanel.restore') }}
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.script-columns.focus { grid-template-columns: minmax(0,1fr); }
.col :deep(textarea) { font-size:15px; line-height:1.9; padding:16px; height:55dvh; }
.panel-header { position:sticky; top:0; z-index:2; background:var(--color-surface); padding:10px 0; }
@media(max-width:760px) { .studio-panel .panel-header { position:static; } }
.panel-header { display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.panel-header h2 { margin: 0 0 6px; font-size: 20px; }
.panel-hint { margin: 0; color: var(--color-muted); font-size: 13px; }
.panel-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.panel-actions :deep(.el-button + .el-button) { margin-left: 0; }
.studio-panel :deep(.el-table__row) { cursor: pointer; }
.script-columns { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.col-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 14px; font-weight: 500; }
.streaming { color: var(--color-primary); font-size: 12px; font-weight: 400; }
.status-log { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.status-item { padding: 2px 8px; background: var(--color-bg); border-radius: 4px; font-size: 12px; color: var(--color-muted); }
@media (max-width: 760px) {
  .script-columns { grid-template-columns: minmax(0, 1fr); }
}
</style>
