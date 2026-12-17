<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useTaskStore } from '@/stores/task'
import { useAgentStore } from '@/stores/agent'
import { useRoute, useRouter } from 'vue-router'
import BrandMark from '@/components/BrandMark.vue'
import { ArrowLeft, Setting, Document, Files, Film, List, VideoCamera } from '@element-plus/icons-vue'
import { ElButton, ElIcon } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import ScriptPanel from '@/components/studio/ScriptPanel.vue'
import AssetsPanel from '@/components/studio/AssetsPanel.vue'
import StoryboardPanel from '@/components/studio/StoryboardPanel.vue'
import VideosPanel from '@/components/studio/VideosPanel.vue'
import ExportPanel from '@/components/studio/ExportPanel.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const store = useDramaStore()
const agent = useAgentStore()
const tasks = useTaskStore()
let detached = false
onUnmounted(() => {
  detached = true
  agent.cancel()
  tasks.stopPolling()
})
const dramaId = Number(route.params.dramaId)
const episodeId = Number(route.params.episodeId)

const icons = [Document, Files, Film, List, VideoCamera]
const labels = ['script','assets','board','tasks','export']
const stages = [
  { id: 'script', labelKey: 'studio.script', descKey: 'studio.scriptDesc' },
  { id: 'assets', labelKey: 'studio.assets', descKey: 'studio.assetsDesc' },
  { id: 'storyboard', labelKey: 'studio.storyboard', descKey: 'studio.storyboardDesc' },
  { id: 'videos', labelKey: 'studio.videos', descKey: 'studio.videosDesc' },
  { id: 'export', labelKey: 'studio.export', descKey: 'studio.exportDesc' },
] as const

type StageId = (typeof stages)[number]['id']
const scriptPanel = ref<InstanceType<typeof ScriptPanel> | null>(null)
const activeStage = ref<StageId>('script')
const exportPanel = ref<InstanceType<typeof ExportPanel> | null>(null)
const requestedShot = ref<number>()
const phase = ref<'loading' | 'ready' | 'failed'>('loading')
async function load() {
  phase.value = 'loading'
  try {
    const [, ep] = await Promise.all([store.getDrama(dramaId), store.getEpisode(episodeId)])
    if (detached) return
    if (ep.drama_id !== dramaId) throw new Error()
    phase.value = 'ready'
    void tasks.startPolling(dramaId, episodeId)
  } catch {
    phase.value = 'failed'
  }
}
function locate(id: number) {
  requestedShot.value = id
  void goStage('storyboard')
}

// 步骤记忆：刷新页面后回到上次所在阶段
const storageKey = computed(() => `ai-drama:studio:${episodeId}:stage`)
onMounted(() => {
  const saved = (route.query.stage || localStorage.getItem(storageKey.value)) as StageId | null
  if (saved && stages.some((s) => s.id === saved)) activeStage.value = saved
  if (route.query.stage) {
    localStorage.setItem(storageKey.value, activeStage.value)
    void router.replace({ path: route.path })
  }
  void load()
})

async function goStage(id: StageId): Promise<void> {
  if (id !== 'script' && scriptPanel.value && !(await scriptPanel.value.canLeave())) return
  if (id !== 'export' && exportPanel.value && !(await exportPanel.value.canLeave())) return
  if (id !== 'storyboard') requestedShot.value = undefined
  activeStage.value = id
  localStorage.setItem(storageKey.value, id)
}
</script>

<template>
  <div class="studio">
    <header class="studio-header">
      <RouterLink to="/" :aria-label="t('home.title')"><BrandMark /></RouterLink>
      <el-button link :icon="ArrowLeft" :aria-label="t('studio.back')" @click="router.push('/drama/' + dramaId)">
        {{ t('studio.back') }}
      </el-button>
      <b class="studio-header__title">{{ store.currentDrama?.title }} · {{ t('studio.episodeNo', { n: store.currentEpisode?.episode_number ?? '?' }) }}</b>
      <nav class="studio-stages">
        <button v-for="(stage, i) in stages" :key="stage.id" class="studio-stage"
          :aria-current="activeStage === stage.id ? 'step' : undefined"
          :title="t(stage.descKey)" @click="goStage(stage.id)">
          <el-icon><component :is="icons[i]" /></el-icon>
          <span>{{ t('ui.' + labels[i]) }}</span>
          <small v-if="stage.id === 'videos' && tasks.activeCount">{{ tasks.activeCount }}</small>
        </button>
      </nav>
      <el-button link :icon="Setting" :aria-label="t('nav.settings')" @click="router.push('/settings')" />
    </header>
    <div v-if="phase === 'failed'" class="failure" role="alert">
      {{ t('ui.failed') }} <el-button @click="load">{{ t('common.retry') }}</el-button>
    </div>
    <div v-else-if="phase === 'loading'" class="page">{{ t('common.loading') }}</div>
    <main v-else class="studio-body" :class="{ editing: activeStage === 'storyboard' }">
      <ScriptPanel ref="scriptPanel" v-if="activeStage === 'script'" :episode-id="episodeId" @next="goStage('assets')" />
      <AssetsPanel v-else-if="activeStage === 'assets'" :episode-id="episodeId" @next="goStage('storyboard')" />
      <StoryboardPanel
        :requested-shot="requestedShot"
        v-else-if="activeStage === 'storyboard'"
        :episode-id="episodeId"
        @prev="goStage('assets')"
        @next="goStage('videos')"
      />
      <VideosPanel v-else-if="activeStage === 'videos'" :episode-id="episodeId" @next="goStage('export')" />
      <ExportPanel v-else ref="exportPanel" @locate="locate" :episode-id="episodeId" />
    </main>
  </div>
</template>
