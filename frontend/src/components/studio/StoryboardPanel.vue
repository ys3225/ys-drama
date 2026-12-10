<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useAgentStore } from '@/stores/agent'
import { useDramaStore } from '@/stores/drama'
import { useTaskStore } from '@/stores/task'
import {
  deleteStoryboard,
  listStoryboards,
  updateStoryboard,
  type Storyboard,
} from '@/api/storyboards'

const props = defineProps<{ episodeId: number }>()
const emit = defineEmits<{ (e: 'next'): void; (e: 'prev'): void }>()

const { t } = useI18n()
const agent = useAgentStore()
const store = useDramaStore()
const taskStore = useTaskStore()

const boards = ref<Storyboard[]>([])
const loading = ref(false)
const editing = ref<Storyboard | null>(null)
const editForm = ref({ title: '', description: '', video_prompt: '', duration: 10 })

const totalDuration = computed(() =>
  boards.value.reduce((sum, b) => sum + (b.duration ?? 0), 0),
)
const readyCount = computed(() => boards.value.filter((b) => b.video_url).length)

/** 是否有本集分镜正在生成视频（用于禁用按钮与自动刷新） */
function busy(board: Storyboard): boolean {
  return taskStore.tasks.some(
    (item) =>
      taskStore.isActive(item) &&
      item.type === 'video' &&
      item.storyboard_id === board.id,
  )
}

async function reload(): Promise<void> {
  loading.value = true
  try {
    boards.value = await listStoryboards(props.episodeId)
  } catch {
    boards.value = []
  } finally {
    loading.value = false
  }
}

async function runBreak(): Promise<void> {
  await agent.runBreakStoryboards(props.episodeId)
  if (agent.error) {
    ElMessage.error(agent.error)
    return
  }
  await reload()
  ElMessage.success(t('studio.storyboardPanel.broken', { n: boards.value.length }))
}

async function generateVideo(board: Storyboard): Promise<void> {
  const prompt = board.video_prompt?.trim()
  if (!prompt) {
    ElMessage.warning(t('studio.storyboardPanel.noPrompt'))
    return
  }
  const episode = store.currentEpisode
  const created = await taskStore.generateVideo({
    storyboard_id: board.id,
    prompt,
    duration: board.duration ?? undefined,
    config_id: episode?.video_config_id ?? undefined,
  })
  if (!created) {
    ElMessage.error(taskStore.error || t('studio.storyboardPanel.submitFailed'))
    return
  }
  ElMessage.success(t('studio.storyboardPanel.videoSubmitted', { id: created.id }))
}

function openEdit(board: Storyboard): void {
  editing.value = board
  editForm.value = {
    title: board.title ?? '',
    description: board.description ?? '',
    video_prompt: board.video_prompt ?? '',
    duration: board.duration ?? 10,
  }
}

async function saveEdit(): Promise<void> {
  if (!editing.value) return
  try {
    await updateStoryboard(editing.value.id, { ...editForm.value })
    ElMessage.success(t('studio.saved'))
    editing.value = null
    await reload()
  } catch {
    ElMessage.error(t('common.failed'))
  }
}

async function remove(board: Storyboard): Promise<void> {
  try {
    await ElMessageBox.confirm(
      t('studio.storyboardPanel.deleteConfirm', {
        n: board.storyboard_number,
        title: board.title ?? '',
      }),
      t('studio.storyboardPanel.deleteTitle'),
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await deleteStoryboard(board.id)
    await reload()
  } catch {
    ElMessage.error(t('studio.storyboardPanel.deleteFailed'))
  }
}

// 视频任务全部结束后刷新，拿到新回填的 video_url
watch(
  () => taskStore.activeCount,
  (now, before) => {
    if (before > 0 && now === 0) void reload()
  },
)

onMounted(async () => {
  await store.getEpisode(props.episodeId)
  await reload()
  await taskStore.load()
})
</script>

<template>
  <div class="studio-panel">
    <div class="panel-head">
      <div>
        <h2>{{ t('studio.storyboard') }}</h2>
        <p class="panel-sub">
          {{ t('studio.storyboardPanel.summary', {
            total: boards.length,
            duration: totalDuration,
            ready: readyCount,
          }) }}
        </p>
      </div>
      <div class="head-actions">
        <el-button :disabled="agent.running" @click="emit('prev')">{{ t('common.prev') }}</el-button>
        <el-button type="primary" :loading="agent.running" @click="runBreak">
          {{ t('studio.storyboardPanel.break') }}
        </el-button>
        <el-button :disabled="agent.running" @click="emit('next')">{{ t('common.next') }}</el-button>
      </div>
    </div>

    <el-alert
      v-if="agent.error"
      :title="agent.error"
      type="error"
      show-icon
      :closable="false"
      class="panel-alert"
    />

    <div v-if="agent.statusLog.length" class="status-log">
      <div v-for="(line, index) in agent.statusLog" :key="index" class="status-line">
        · {{ line }}
      </div>
    </div>

    <el-empty
      v-if="!loading && !boards.length"
      :description="t('studio.storyboardPanel.empty')"
    />

    <div v-loading="loading" class="board-list">
      <div v-for="board in boards" :key="board.id" class="board-card">
        <div class="board-head">
          <span class="number">#{{ board.storyboard_number }}</span>
          <strong class="title">{{ board.title || t('studio.storyboardPanel.untitled') }}</strong>
          <el-tag size="small" type="info">{{ board.duration ?? 0 }}s</el-tag>
          <el-tag v-if="board.shot_type" size="small" effect="plain">{{ board.shot_type }}</el-tag>
          <el-tag v-if="board.scene_name" size="small" effect="plain">
            {{ board.scene_name }}
          </el-tag>
          <span class="spacer" />
          <el-button size="small" :disabled="busy(board)" :loading="busy(board)" @click="generateVideo(board)">
            {{
              board.video_url
                ? t('studio.storyboardPanel.regenerate')
                : t('studio.storyboardPanel.generate')
            }}
          </el-button>
          <el-button size="small" text @click="openEdit(board)">{{ t('common.edit') }}</el-button>
          <el-button size="small" text type="danger" @click="remove(board)">{{ t('common.delete') }}</el-button>
        </div>

        <p v-if="board.description" class="desc">{{ board.description }}</p>

        <div v-if="board.characters.length || board.props.length" class="tags">
          <el-tag
            v-for="c in board.characters"
            :key="`c-${c.character_id}`"
            size="small"
            type="success"
            effect="plain"
          >
            @{{ c.name }}{{ c.styling_name ? ` · ${c.styling_name}` : '' }}
          </el-tag>
          <el-tag
            v-for="p in board.props"
            :key="`p-${p.prop_id}`"
            size="small"
            effect="plain"
          >
            {{ t('studio.storyboardPanel.propTag', { name: p.name }) }}
          </el-tag>
        </div>

        <details v-if="board.video_prompt" class="prompt-box">
          <summary>{{ t('studio.storyboardPanel.promptBox') }}</summary>
          <pre>{{ board.video_prompt }}</pre>
        </details>

        <video v-if="board.video_url" :src="board.video_url" class="preview" controls />
      </div>
    </div>

    <el-dialog v-model="editing" :title="t('studio.storyboardPanel.editTitle')" width="640px">
      <el-form v-if="editing" label-width="90px">
        <el-form-item :label="t('studio.storyboardPanel.titleLabel')">
          <el-input v-model="editForm.title" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.durationLabel')">
          <el-input-number v-model="editForm.duration" :min="1" :max="60" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.descriptionLabel')">
          <el-input v-model="editForm.description" type="textarea" :rows="5" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.promptLabel')">
          <el-input v-model="editForm.video_prompt" type="textarea" :rows="6" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editing = null">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" @click="saveEdit">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
h2 { margin: 0; font-size: 20px; }
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.panel-sub { margin: 6px 0 0; font-size: 12px; color: var(--color-muted); }
.head-actions { display: flex; gap: 8px; }
.panel-alert { margin: 12px 0; }
.status-log {
  margin: 12px 0;
  padding: 10px 12px;
  background: var(--el-fill-color-light);
  border-radius: 6px;
  font-size: 12px;
  color: var(--color-muted);
  max-height: 120px;
  overflow: auto;
}
.status-line { line-height: 1.7; }
.board-list { display: flex; flex-direction: column; gap: 12px; margin-top: 12px; }
.board-card { border: 1px solid var(--color-border); border-radius: 8px; padding: 12px 14px; }
.board-head { display: flex; align-items: center; gap: 8px; }
.number { font-weight: 600; color: var(--color-primary, #409eff); }
.title { font-size: 14px; }
.spacer { flex: 1; }
.desc { margin: 10px 0 0; font-size: 13px; line-height: 1.8; white-space: pre-wrap; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.prompt-box { margin-top: 10px; font-size: 12px; color: var(--color-muted); }
.prompt-box pre { margin: 6px 0 0; white-space: pre-wrap; font-family: inherit; }
.preview { margin-top: 10px; width: 320px; border-radius: 6px; background: #000; }
</style>
