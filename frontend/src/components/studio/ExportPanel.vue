<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import {
  composeEpisode,
  listStoryboards,
  type ComposeResult,
  type Storyboard,
} from '@/api/storyboards'

const props = defineProps<{ episodeId: number }>()
const { t } = useI18n()
const store = useDramaStore()

const boards = ref<Storyboard[]>([])
const composing = ref(false)
const result = ref<ComposeResult | null>(null)
const attempt = ref(0)

const ready = computed(() => boards.value.filter((b) => b.video_url))
const missing = computed(() =>
  boards.value.filter((b) => !b.video_url).map((b) => b.storyboard_number),
)
const totalDuration = computed(() => ready.value.reduce((sum, b) => sum + (b.duration ?? 0), 0))
const canCompose = computed(() => ready.value.length > 0 && !composing.value)

async function reload(): Promise<void> {
  try {
    boards.value = await listStoryboards(props.episodeId)
  } catch {
    boards.value = []
  }
}

async function compose(): Promise<void> {
  composing.value = true
  result.value = null
  try {
    const res = await composeEpisode(props.episodeId, attempt.value)
    result.value = res
    attempt.value += 1
    if (res.missing_storyboards.length) {
      ElMessage.warning(
        t('studio.exportPanel.composedWithMissing', {
          segments: res.segments,
          list: res.missing_storyboards.join(', '),
        }),
      )
    } else {
      ElMessage.success(
        t('studio.exportPanel.composed', {
          duration: res.duration.toFixed(1),
          cues: res.cues,
        }),
      )
    }
    await store.getEpisode(props.episodeId)
    await reload()
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : t('studio.exportPanel.failed'))
  } finally {
    composing.value = false
  }
}

onMounted(async () => {
  await store.getEpisode(props.episodeId)
  await reload()
  const url = store.currentEpisode?.video_url
  if (url) {
    result.value = {
      url,
      relative: '',
      duration: store.currentEpisode?.duration ?? 0,
      width: null,
      height: null,
      segments: 0,
      cues: 0,
      missing_storyboards: [],
    }
  }
})
</script>

<template>
  <div class="studio-panel">
    <div class="panel-head">
      <div>
        <h2>{{ t('studio.export') }}</h2>
        <p class="panel-sub">
          {{ t('studio.exportPanel.summary', {
            ready: ready.length,
            total: boards.length,
            duration: totalDuration,
          }) }}
        </p>
      </div>
      <el-button type="primary" :loading="composing" :disabled="!canCompose" @click="compose">
        {{ composing ? t('studio.exportPanel.composing') : t('studio.exportPanel.compose') }}
      </el-button>
    </div>

    <el-alert
      v-if="missing.length"
      :title="t('studio.exportPanel.missingAlert', { list: missing.join(', ') })"
      type="warning"
      show-icon
      :closable="false"
      class="panel-alert"
    />
    <el-alert
      v-if="!boards.length"
      :title="t('studio.exportPanel.empty')"
      type="info"
      show-icon
      :closable="false"
      class="panel-alert"
    />

    <div v-if="result" class="result">
      <video :src="result.url" class="player" controls />
      <div class="meta">
        <span>
          {{
            t('studio.exportPanel.duration', {
              value: result.duration ? result.duration.toFixed(1) : '—',
            })
          }}
        </span>
        <span v-if="result.width">
          · {{ t('studio.exportPanel.resolution', { width: result.width, height: result.height }) }}
        </span>
        <span v-if="result.segments">
          · {{ t('studio.exportPanel.segments', { n: result.segments }) }}
        </span>
        <span v-if="result.cues">· {{ t('studio.exportPanel.cues', { n: result.cues }) }}</span>
      </div>
      <a :href="result.url" download class="download">{{ t('studio.exportPanel.download') }}</a>
    </div>

    <el-empty v-else-if="!composing" :description="t('studio.exportPanel.hint')" />
    <div v-else class="composing">{{ t('studio.exportPanel.working') }}</div>
  </div>
</template>

<style scoped>
h2 { margin: 0; font-size: 20px; }
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.panel-sub { margin: 6px 0 0; font-size: 12px; color: var(--color-muted); }
.panel-alert { margin: 12px 0; }
.result { margin-top: 16px; }
.player { width: 480px; max-width: 100%; border-radius: 8px; background: #000; }
.meta { margin-top: 8px; font-size: 12px; color: var(--color-muted); display: flex; gap: 6px; }
.download { display: inline-block; margin-top: 10px; font-size: 13px; color: var(--color-primary, #409eff); }
.composing { margin-top: 24px; text-align: center; color: var(--color-muted); font-size: 13px; }
</style>
