<script setup lang="ts">
import { computed, onMounted, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import { useTaskStore } from '@/stores/task'
import type { TaskItem } from '@/api/tasks'

const props = defineProps<{ episodeId: number }>()
const emit = defineEmits<{ next: [] }>()
const { t } = useI18n()
const store = useDramaStore()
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

/** 本地落盘优先（稳定），否则用供应商临时地址 */
function mediaUrl(task: TaskItem): string {
  if (task.local_path) return `/static/${task.local_path}`
  return task.result_url ?? ''
}

const mediaTasks = computed(() => taskStore.tasks)

async function retry(task: TaskItem): Promise<void> {
  const created = await taskStore.retry(task.id)
  if (!created) {
    ElMessage.error(taskStore.error)
    return
  }
  ElMessage.success(t('studio.videosPanel.requeued'))
}

onMounted(async () => {
  const ep = await store.getEpisode(props.episodeId)
  await taskStore.loadMeta()
  await taskStore.load(ep.drama_id)
  taskStore.startPolling(ep.drama_id)
})

onUnmounted(() => taskStore.stopPolling())
</script>

<template>
  <div class="studio-panel">
    <div class="panel-header">
      <h2>{{ t('studio.videos') }} · {{ t('studio.videosPanel.tasksTitle') }}</h2>
      <div class="actions">
        <span v-if="taskStore.activeCount" class="busy-hint">
          {{ t('studio.videosPanel.busy', { n: taskStore.activeCount }) }}
        </span>
        <el-button @click="taskStore.load()">{{ t('common.refresh') }}</el-button>
        <el-button type="primary" @click="emit('next')">
          {{ t('studio.scriptPanel.nextToAssets', { stage: t('studio.export') }) }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="taskStore.error"
      type="warning"
      :title="taskStore.error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <el-alert
      type="info"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
      :title="t('studio.videosPanel.hint')"
    />

    <div v-loading="taskStore.loading" class="task-list">
      <el-empty v-if="!mediaTasks.length" :description="t('studio.videosPanel.empty')" :image-size="90" />
      <div v-for="task in mediaTasks" :key="task.id" class="task-row">
        <div class="task-preview">
          <el-image
            v-if="task.type === 'image' && mediaUrl(task)"
            :src="mediaUrl(task)"
            fit="cover"
            class="thumb"
          />
          <video
            v-else-if="task.type === 'video' && mediaUrl(task)"
            :src="mediaUrl(task)"
            class="thumb"
            controls
          />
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
          <p class="task-prompt">{{ task.prompt }}</p>
          <p v-if="task.error_msg" class="task-error">{{ task.error_code }}：{{ task.error_msg }}</p>
          <p v-else-if="task.local_path" class="muted">{{ task.local_path }}</p>
        </div>
        <div class="task-actions">
          <el-button
            v-if="task.status === 'failed'"
            size="small"
            type="primary"
            plain
            @click="retry(task)"
          >
            {{ t('common.retry') }}
          </el-button>
        </div>
      </div>
    </div>

    <p class="panel-note">{{ t('studio.videosPanel.note') }}</p>
  </div>
</template>

<style scoped>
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
