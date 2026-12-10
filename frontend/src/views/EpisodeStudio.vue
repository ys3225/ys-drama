<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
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
const dramaId = Number(route.params.dramaId)
const episodeId = Number(route.params.episodeId)

const stages = [
  { id: 'script', labelKey: 'studio.script', descKey: 'studio.scriptDesc' },
  { id: 'assets', labelKey: 'studio.assets', descKey: 'studio.assetsDesc' },
  { id: 'storyboard', labelKey: 'studio.storyboard', descKey: 'studio.storyboardDesc' },
  { id: 'videos', labelKey: 'studio.videos', descKey: 'studio.videosDesc' },
  { id: 'export', labelKey: 'studio.export', descKey: 'studio.exportDesc' },
] as const

type StageId = (typeof stages)[number]['id']
const activeStage = ref<StageId>('script')

// 步骤记忆：刷新页面后回到上次所在阶段
const storageKey = computed(() => `ai-drama:studio:${episodeId}:stage`)
onMounted(() => {
  const saved = localStorage.getItem(storageKey.value) as StageId | null
  if (saved && stages.some((s) => s.id === saved)) activeStage.value = saved
  void store.getEpisode(episodeId)
})

function goStage(id: StageId): void {
  activeStage.value = id
  localStorage.setItem(storageKey.value, id)
}
</script>

<template>
  <div class="studio">
    <header class="studio-header">
      <el-button link :icon="ArrowLeft" @click="router.push(`/drama/${dramaId}`)">
        {{ t('studio.back') }}
      </el-button>
      <span class="studio-header__title">
        {{ store.currentDrama?.title ?? t('studio.dramaFallback') }} ·
        {{ t('studio.episodeNo', { n: store.currentEpisode?.episode_number ?? '?' }) }}
      </span>
      <div class="studio-header__spacer" />
    </header>

    <nav class="studio-stages">
      <button
        v-for="(stage, index) in stages"
        :key="stage.id"
        class="studio-stage"
        :class="{ 'is-active': activeStage === stage.id }"
        @click="goStage(stage.id)"
      >
        <div class="studio-stage__label">{{ index + 1 }}. {{ t(stage.labelKey) }}</div>
        <div class="studio-stage__desc">{{ t(stage.descKey) }}</div>
      </button>
    </nav>

    <main class="studio-body">
      <ScriptPanel v-if="activeStage === 'script'" :episode-id="episodeId" @next="goStage('assets')" />
      <AssetsPanel v-else-if="activeStage === 'assets'" :episode-id="episodeId" @next="goStage('storyboard')" />
      <StoryboardPanel
        v-else-if="activeStage === 'storyboard'"
        :episode-id="episodeId"
        @prev="goStage('assets')"
        @next="goStage('videos')"
      />
      <VideosPanel v-else-if="activeStage === 'videos'" :episode-id="episodeId" @next="goStage('export')" />
      <ExportPanel v-else :episode-id="episodeId" />
    </main>
  </div>
</template>
