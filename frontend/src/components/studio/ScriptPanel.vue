<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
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
const saving = ref(false)

onMounted(() => {
  void store.getEpisode(props.episodeId).then((ep) => {
    novel.value = ep.content ?? ''
    script.value = ep.script_content ?? ''
  })
})

watch(
  () => props.episodeId,
  (id) => {
    void store.getEpisode(id).then((ep) => {
      novel.value = ep.content ?? ''
      script.value = ep.script_content ?? ''
    })
  },
)

async function saveNovel(): Promise<void> {
  saving.value = true
  try {
    await store.saveContent(props.episodeId, novel.value)
    ElMessage.success(t('studio.scriptPanel.novelSaved'))
  } finally {
    saving.value = false
  }
}

async function saveScript(): Promise<void> {
  saving.value = true
  try {
    const text = agent.streamText || script.value
    await store.saveScript(props.episodeId, text)
    script.value = text
    ElMessage.success(t('studio.saved'))
  } finally {
    saving.value = false
  }
}

async function rewrite(): Promise<void> {
  if (!novel.value.trim()) {
    ElMessage.warning(t('studio.scriptPanel.novelRequired'))
    return
  }
  saving.value = true
  try {
    await store.saveContent(props.episodeId, novel.value)
  } finally {
    saving.value = false
  }
  const result = await agent.runRewrite(props.episodeId)
  if (agent.error) {
    ElMessage.error(agent.error)
    return
  }
  if (result) {
    script.value = result
    await store.saveScript(props.episodeId, result)
    ElMessage.success(t('studio.scriptPanel.rewritten'))
  }
}
</script>

<template>
  <div class="studio-panel">
    <div class="panel-header">
      <div>
        <h2>{{ t('studio.script') }}</h2>
        <p class="panel-hint">{{ t('studio.scriptPanel.hint') }}</p>
      </div>
      <div class="panel-actions">
        <el-button
          type="primary"
          :loading="agent.running"
          :disabled="agent.running"
          @click="rewrite"
        >
          {{ agent.running ? t('studio.scriptPanel.rewriting') : t('studio.scriptPanel.rewrite') }}
        </el-button>
        <el-button :loading="saving" :disabled="agent.running" @click="saveScript">
          {{ t('studio.save') }}
        </el-button>
        <el-button type="success" @click="emit('next')">
          {{ t('studio.scriptPanel.nextToAssets', { stage: t('studio.assets') }) }}
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="agent.error"
      type="error"
      :title="agent.error"
      show-icon
      :closable="false"
      style="margin-bottom: 12px"
    />

    <div class="script-columns">
      <div class="col">
        <div class="col-head">
          <span>{{ t('studio.scriptPanel.novelTitle') }}</span>
          <el-button link size="small" :disabled="agent.running" @click="saveNovel">
            {{ t('studio.scriptPanel.saveNovel') }}
          </el-button>
        </div>
        <el-input
          v-model="novel"
          type="textarea"
          :rows="16"
          :placeholder="t('studio.scriptPanel.novelPlaceholder')"
          resize="none"
          :disabled="agent.running"
        />
      </div>
      <div class="col">
        <div class="col-head">
          <span>{{ t('studio.scriptPanel.scriptTitle') }}</span>
          <span v-if="agent.running" class="streaming">{{ t('studio.scriptPanel.generating') }}</span>
        </div>
        <el-input
          :model-value="agent.streamText || script"
          type="textarea"
          :rows="16"
          :placeholder="t('studio.scriptPanel.scriptPlaceholder')"
          resize="none"
          readonly
        />
      </div>
    </div>

    <div v-if="agent.statusLog.length" class="status-log">
      <span v-for="(line, i) in agent.statusLog" :key="i" class="status-item">{{ line }}</span>
    </div>
  </div>
</template>

<style scoped>
.panel-header { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 16px; }
.panel-header h2 { margin: 0 0 6px; font-size: 20px; }
.panel-hint { margin: 0; color: var(--color-muted); font-size: 13px; }
.panel-actions { display: flex; gap: 8px; }
.script-columns { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.col-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 14px; font-weight: 500; }
.streaming { color: var(--color-primary); font-size: 12px; font-weight: 400; }
.status-log { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 12px; }
.status-item { padding: 2px 8px; background: var(--color-bg); border-radius: 4px; font-size: 12px; color: var(--color-muted); }
</style>
