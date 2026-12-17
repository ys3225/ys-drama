<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElAlert, ElButton, ElDialog, ElEmpty, ElImage, ElMessage, ElMessageBox, ElTag } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useTaskStore } from '@/stores/task'
import { getTasks, type TaskItem } from '@/api/tasks'

const props = defineProps<{ episodeId?: number }>()
const emit = defineEmits<{ next: [] }>()
const { t } = useI18n()
const taskStore = useTaskStore()

const statusTextKey: Record<string, string> = {
  processing: 'studio.videosPanel.statusProcessing',
  submitting: 'studio.videosPanel.statusSubmitting',
  completed: 'studio.videosPanel.statusCompleted',
  failed: 'studio.videosPanel.statusFailed',
}
const statusType: Record<string, 'info' | 'warning' | 'success' | 'danger'> = {
  processing: 'info',
  submitting: 'warning',
  completed: 'success',
  failed: 'danger',
}

/** 状态文案：认识的走词条，不认识的原样显示（后端新增状态时不至于白屏） */
function statusLabel(status: string | null | undefined): string {
  const key = statusTextKey[status ?? '']
  return key ? t(key) : (status ?? '')
}

/** 只播放已保存到本地的媒体。 */
function mediaUrl(task: TaskItem): string {
  if (task.local_path) return `/static/${task.local_path}`
  return ''
}

const filters = ['all', 'active', 'failed', 'completed'] as const
const filter = ref<typeof filters[number]>('all')
const history = ref<TaskItem[]>([])
const globalTasks = ref<TaskItem[]>([])
const fetching = ref(false)
const failed = ref(false)
const exhausted = ref(false)
const playing = ref<TaskItem>()
const retrying = ref<number>()
const size = 50
const recent = computed(() => props.episodeId ? taskStore.tasks : globalTasks.value)
const tasks = computed(() => {
  const ids = new Set(recent.value.map(row => row.id))
  return [...recent.value, ...history.value.filter(row => !ids.has(row.id))].sort((a, b) => b.id - a.id)
})
const mediaTasks = computed(() => tasks.value.filter(row => filter.value === 'all'
  || (filter.value === 'active' ? taskStore.isActive(row) : row.status === filter.value)))
const activeCount = computed(() => recent.value.filter(taskStore.isActive).length)
const busy = computed(() => fetching.value || (!!props.episodeId && taskStore.loading))
const error = computed(() => failed.value ? t('ui.checkLater') : props.episodeId ? taskStore.error : '')
const cursor = computed(() => history.value.at(-1)?.id ?? recent.value[size - 1]?.id)
let timer: ReturnType<typeof setInterval> | undefined
let revision = 0
watch(() => taskStore.paused, paused => {
  revision++
  if (!paused && !props.episodeId) void fetchTasks()
})
async function fetchTasks(more = false, poll = false) {
  if (busy.value || taskStore.paused) return
  const current = ++revision
  if (!poll) fetching.value = true
  try {
    if (!more && props.episodeId) {
      await taskStore.load()
    } else {
      const rows = await getTasks({
        episode_id: props.episodeId, include_active: !more, limit: size,
        before_id: more ? cursor.value : undefined,
      })
      if (current !== revision) return
      if (more) {
        exhausted.value = rows.length < size
        history.value.push(...rows)
      } else globalTasks.value = rows
    }
    if (!more && !poll) {
      history.value = []
      exhausted.value = false
    }
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    if (!poll) fetching.value = false
  }
}

async function retry(task: TaskItem): Promise<void> {
  if (task.retry_requires_confirmation) {
    try {
      await ElMessageBox.confirm(t('studio.videosPanel.confirmRetry'), t('common.tip'), { type: 'warning' })
    } catch {
      return
    }
  }
  if (retrying.value) return
  retrying.value = task.id
  const created = await taskStore.retry(task.id, task.retry_requires_confirmation)
  retrying.value = undefined
  if (!created) {
    ElMessage.error(taskStore.error)
    return
  }
  ElMessage.success(t('studio.videosPanel.requeued'))
  if (!props.episodeId) await fetchTasks()
}

onMounted(() => {
  void fetchTasks()
  if (!props.episodeId) timer = setInterval(() => {
    if (activeCount.value && !document.hidden) void fetchTasks(false, true)
  }, 3000)
})
onUnmounted(() => {
  revision++
  clearInterval(timer)
})


</script>

<template>
  <div :class="episodeId ? 'studio-panel' : 'page'">
    <div class="panel-header">
      <h2>{{ t('studio.videosPanel.tasksTitle') }}</h2>
      <div class="actions">
        <span v-if="activeCount" class="busy-hint">
          {{ t('studio.videosPanel.busy', { n: activeCount }) }}
        </span>
        <el-button @click="fetchTasks()">{{ t('common.refresh') }}</el-button>
        <el-button v-if="episodeId" type="primary" @click="emit('next')">
          {{ t('studio.scriptPanel.nextToAssets', { stage: t('studio.export') }) }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="error"
      type="warning"
      :title="error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <el-alert
      v-if="episodeId"
      type="info"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="t('studio.videosPanel.hint')"
    />

    <div class="line filters">
      <el-button v-for="f in filters" :key="f" :type="filter === f ? 'primary' : 'default'" @click="filter = f">
        {{ t(f === 'failed' ? 'studio.videosPanel.statusFailed' : f === 'completed' ? 'studio.videosPanel.statusCompleted' : 'ui.' + f) }}
      </el-button>
    </div>
    <div v-loading="busy" class="task-list">
      <el-empty v-if="!error && !busy && !mediaTasks.length" :description="t('studio.videosPanel.empty')" :image-size="90" />
      <div v-for="task in mediaTasks" :key="task.id" class="task-row">
        <div class="task-preview">
          <el-image
            v-if="task.type === 'image' && mediaUrl(task)"
            :src="mediaUrl(task)"
            loading="lazy" fit="cover"
            class="thumb"
          />
          <button v-else-if="task.type === 'video' && mediaUrl(task)" class="thumb play"
            @click="playing = task">▶ {{ t('ui.play') }}</button>
          <div v-else class="thumb placeholder">—</div>
        </div>
        <div class="task-body">
          <div class="task-head">
            <span class="task-id">#{{ task.id }}</span>
            <el-tag size="small" :type="statusType[task.status ?? ''] || 'info'">
              {{ statusLabel(task.status) }}
            </el-tag>
            <span class="muted">
              {{
                task.type === 'video'
                  ? t('studio.videosPanel.kindVideo')
                  : t('studio.videosPanel.kindImage')
              }}
              · {{ task.provider }}/{{ task.model }}
            </span>
          </div>
          <RouterLink v-if="!episodeId && task.drama_id" :to="'/drama/' + task.drama_id">{{ t('nav.home') }} #{{ task.drama_id }}</RouterLink>
          <details v-if="task.prompt"><summary>{{ task.prompt.slice(0, 78) }}</summary>
            <p class="task-prompt">{{ task.prompt }}</p><small>{{ task.local_path }}</small>
          </details>
          <p v-if="task.error_msg" class="task-error">{{ task.error_code }}：{{ task.error_msg }}</p>

        </div>
        <div class="task-actions">
          <el-button
            v-if="task.status === 'failed'"
            size="small"
            type="primary"
            plain
            :disabled="!!retrying" @click="retry(task)"
          >
            {{ t('common.retry') }}
          </el-button>
        </div>
      </div>
    </div>

    <el-button v-if="cursor && !exhausted" :loading="busy" @click="fetchTasks(true)">{{ t('ui.more') }}</el-button>
    <el-dialog :model-value="!!playing" :title="t('ui.play')" width="720px" destroy-on-close @close="playing = undefined">
      <video v-if="playing" :src="mediaUrl(playing)" controls autoplay playsinline />
    </el-dialog>

  </div>
</template>

<style scoped>
.filters { margin: 16px 0; }
.task-row { background:var(--color-surface); }
.task-list { margin-bottom:18px; }
.panel-header,.actions,.task-head { flex-wrap:wrap; gap:10px; }
summary { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; cursor:pointer; margin:6px 0; }
details { overflow-wrap:anywhere; }
.play { border:0; background:#0b0c11; color:var(--color-primary); }
video { display:block; width:100%; max-height:68dvh; }
@media(max-width:640px) {
  .task-row { flex-wrap:wrap; }
  .task-row .task-preview { flex-basis:70px; }
  .task-preview .thumb { width:70px; height:60px; }
  .task-head { overflow-wrap:anywhere; }
}

.panel-header { display: flex; justify-content: space-between; align-items: center; }
.panel-header h2 { margin: 0; font-size: 20px; }
.actions { display: flex; gap: 8px; align-items: center; }
.busy-hint { font-size: 12px; color: var(--color-muted); }
.task-list { display: flex; flex-direction: column; gap: 10px; }
.task-row { display: flex; gap: 12px; padding: 10px; border: 1px solid var(--color-border); border-radius: 6px; }
.task-preview { flex: 0 0 120px; }
.thumb { width: 120px; height: 72px; border-radius: 4px; display: block; object-fit: cover; }
.thumb.placeholder { display: flex; align-items: center; justify-content: center; color: var(--color-muted); background: var(--color-bg); border: 1px dashed var(--color-border); }
.task-body { flex: 1; min-width: 0; }
.task-head { display: flex; align-items: center; gap: 8px; }
.task-id { font-weight: 600; }
.task-prompt { margin: 4px 0; font-size: 12px; }
.task-error { margin: 4px 0; font-size: 12px; color: var(--el-color-danger); }
.muted { color: var(--color-muted); font-size: 12px; }
.task-actions { display: flex; align-items: center; }
.panel-note { margin-top: 12px; text-align: center; color: var(--color-muted); font-size: 12px; }
</style>
