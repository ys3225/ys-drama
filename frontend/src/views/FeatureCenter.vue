<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElButton, ElImage, ElMessage, ElOption, ElSelect, ElTag } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { listDramas } from '@/api/dramas'
import { listEpisodes } from '@/api/episodes'
import { getAssets, type AssetsResult } from '@/api/assets'
import { imageOptions } from '@/api/shotVersions'
import { getComposeState, listStoryboards, type ComposeState } from '@/api/storyboards'
import type { Drama } from '@/api/dramas'
import type { Episode } from '@/api/episodes'
import type { Storyboard } from '@/api/storyboards'

const props = defineProps<{ mode: 'assets' | 'exports' | 'voiceover' }>()
const { t } = useI18n()

const titles = {
  assets: { title: 'feature.assetTitle', sub: 'feature.assetSubtitle' },
  exports: { title: 'feature.exportTitle', sub: 'feature.exportSubtitle' },
  voiceover: { title: 'feature.voiceTitle', sub: 'feature.voiceSubtitle' },
}
const titleKey = computed(() => titles[props.mode].title)
const subtitleKey = computed(() => titles[props.mode].sub)

const dramas = ref<Drama[]>([])
const episodes = ref<Episode[]>([])
const selectedDrama = ref<number | null>(null)
const selectedEpisode = ref<number | null>(null)
const loading = ref(false)
const loadError = ref(false)

const assets = ref<AssetsResult | null>(null)
const imageList = ref<{ id: number; name: string; url: string }[]>([])
const compose = ref<ComposeState | null>(null)
const boards = ref<Storyboard[]>([])

interface Cue { shot: number; speaker: string; text: string; start: number; end: number }
const cues = ref<Cue[]>([])

async function loadDramas(): Promise<void> {
  loading.value = true
  loadError.value = false
  try {
    const data = await listDramas(1, 100)
    dramas.value = data.items
    if (dramas.value.length) {
      selectedDrama.value = dramas.value[0].id
      await onDramaChange(dramas.value[0].id)
    }
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

async function onDramaChange(id: number | null): Promise<void> {
  selectedDrama.value = id
  selectedEpisode.value = null
  resetResults()
  if (id == null) return
  loading.value = true
  loadError.value = false
  try {
    episodes.value = (await listEpisodes(id)).items
    if (props.mode === 'assets') {
      const [a, imgs] = await Promise.all([getAssets(id), imageOptions(id)])
      assets.value = a
      imageList.value = imgs
    }
    if (episodes.value.length) selectedEpisode.value = episodes.value[0].id
    if (props.mode === 'exports' || props.mode === 'voiceover') await onEpisodeChange(selectedEpisode.value)
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

function resetResults(): void {
  assets.value = null
  imageList.value = []
  compose.value = null
  boards.value = []
  cues.value = []
}

async function onEpisodeChange(id: number | null): Promise<void> {
  selectedEpisode.value = id
  compose.value = null
  boards.value = []
  cues.value = []
  if (id == null) return
  loading.value = true
  loadError.value = false
  try {
    if (props.mode === 'exports') {
      compose.value = await getComposeState(id)
    } else if (props.mode === 'voiceover') {
      boards.value = await listStoryboards(id)
      cues.value = extractCues(boards.value)
    }
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

/** 从分镜描述中按字幕契约提取台词：角色名说：「台词」 / 旁白：内容 */
function extractCues(list: Storyboard[]): Cue[] {
  const result: Cue[] = []
  const spoken = /([^。；;\s：:，,]+)说：「([^」]+)」/g
  const narration = /旁白[：:]\s*([^\n。]+)/g
  for (const board of list) {
    const text = board.description ?? ''
    let m: RegExpExecArray | null
    const found: { speaker: string; line: string }[] = []
    spoken.lastIndex = 0
    while ((m = spoken.exec(text)) !== null) found.push({ speaker: m[1], line: m[2] })
    narration.lastIndex = 0
    while ((m = narration.exec(text)) !== null) found.push({ speaker: '旁白', line: m[1] })
    const dur = board.duration || 3
    found.forEach((item, i) => {
      const start = i * dur / found.length
      result.push({
        shot: board.storyboard_number,
        speaker: item.speaker,
        text: item.line,
        start,
        end: start + dur / found.length,
      })
    })
  }
  return result
}

function srtTime(sec: number): string {
  const ms = Math.max(0, Math.round(sec * 1000))
  const h = String(Math.floor(ms / 3600000)).padStart(2, '0')
  const m = String(Math.floor((ms % 3600000) / 60000)).padStart(2, '0')
  const s = String(Math.floor((ms % 60000) / 1000)).padStart(2, '0')
  const mm = String(ms % 1000).padStart(3, '0')
  return `${h}:${m}:${s},${mm}`
}

function downloadSrt(): void {
  const body = cues.value.map((c, i) =>
    `${i + 1}\n${srtTime(c.start)} --> ${srtTime(c.end)}\n${c.speaker}：${c.text}\n`
  ).join('\n')
  const blob = new Blob(['\uFEFF' + body], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  const drama = dramas.value.find((d) => d.id === selectedDrama.value)
  const ep = episodes.value.find((e) => e.id === selectedEpisode.value)
  a.href = url
  a.download = `${drama?.title ?? 'drama'}_第${ep?.episode_number ?? 1}集.srt`
  a.click()
  URL.revokeObjectURL(url)
  ElMessage.success(t('feature.srtDone'))
}

function openUrl(url: string): void {
  window.open(url, '_blank')
}

const allVersions = computed(() => {
  if (!compose.value) return []
  const list = [...compose.value.history]
  if (compose.value.result && !list.some((v) => v.asset_id === compose.value!.result!.asset_id)) {
    list.unshift(compose.value.result)
  }
  return list
})

watch(() => props.mode, () => { resetResults(); void loadDramas() }, { immediate: true })
</script>

<template>
  <div class="page feature">
    <header class="page-header">
      <div>
        <h1>{{ t(titleKey) }}</h1>
        <p class="page-subtitle">{{ t(subtitleKey) }}</p>
      </div>
      <el-button v-if="mode === 'voiceover' && cues.length" type="primary" @click="downloadSrt">
        {{ t('feature.downloadSrt') }}
      </el-button>
    </header>

    <div class="filters">
      <el-select :model-value="selectedDrama" :placeholder="t('feature.selectDrama')" @update:model-value="onDramaChange">
        <el-option v-for="d in dramas" :key="d.id" :label="d.title" :value="d.id" />
      </el-select>
      <el-select
        v-if="mode !== 'assets'"
        :model-value="selectedEpisode"
        :placeholder="t('feature.selectEpisode')"
        @update:model-value="onEpisodeChange"
      >
        <el-option v-for="e in episodes" :key="e.id" :label="`第 ${e.episode_number} 集 · ${e.title || ''}`" :value="e.id" />
      </el-select>
    </div>

    <p v-if="loadError" class="failure">{{ t('feature.loadFail') }}</p>
    <p v-else-if="loading" class="muted">{{ t('feature.loading') }}</p>
    <p v-else-if="!dramas.length" class="muted">{{ t('feature.noDrama') }}</p>

    <!-- 素材库 -->
    <template v-if="mode === 'assets' && assets">
      <section v-for="group in [
        { label: 'feature.characters', items: assets.characters, nameKey: 'name' },
        { label: 'feature.scenes', items: assets.scenes, nameKey: 'location' },
        { label: 'feature.props', items: assets.props, nameKey: 'name' },
      ]" :key="group.label" class="feature-section">
        <h2>{{ t(group.label) }} <span class="count">{{ group.items.length }}</span></h2>
        <div v-if="group.items.length" class="asset-grid">
          <div v-for="item in group.items" :key="item.id" class="asset-card">
            <el-image v-if="item.image_url" :src="item.image_url" fit="cover" :preview-src-list="[item.image_url]" class="asset-img" />
            <div v-else class="asset-img asset-placeholder">—</div>
            <div class="asset-name">{{ (item as Record<string, unknown>)[group.nameKey] || `#${item.id}` }}</div>
            <div class="asset-desc">{{ ((item as unknown as Record<string, string>).appearance) || ((item as unknown as Record<string, string>).prompt) || ((item as unknown as Record<string, string>).description) || '' }}</div>
          </div>
        </div>
        <p v-else class="muted">{{ t('feature.noAssets') }}</p>
      </section>
      <section class="feature-section">
        <h2>{{ t('feature.images') }} <span class="count">{{ imageList.length }}</span></h2>
        <div v-if="imageList.length" class="asset-grid">
          <div v-for="img in imageList" :key="img.id" class="asset-card">
            <el-image :src="img.url" fit="cover" :preview-src-list="imageList.map(i => i.url)" class="asset-img" />
            <div class="asset-name">{{ img.name }}</div>
            <a :href="img.url" :download="img.name" class="dl">{{ t('feature.download') }}</a>
          </div>
        </div>
        <p v-else class="muted">{{ t('feature.noAssets') }}</p>
      </section>
    </template>

    <!-- 导出记录 -->
    <template v-else-if="mode === 'exports' && compose">
      <div v-if="!allVersions.length" class="muted">{{ t('feature.noExport') }}</div>
      <div v-else class="export-list">
        <div v-for="(v, i) in allVersions" :key="v.asset_id + '-' + i" class="export-card">
          <video v-if="v.url" :src="v.url" controls playsinline class="export-video" />
          <div class="export-meta">
            <div class="export-title">
              {{ t('feature.version') }} {{ allVersions.length - i }}
              <el-tag v-if="(v as Record<string, unknown>).published" size="small" type="success">{{ t('feature.published') }}</el-tag>
              <el-tag v-if="v.preview" size="small" type="warning">预览</el-tag>
            </div>
            <div class="muted small">{{ v.created_at }} · {{ t('feature.duration') }} {{ v.duration }}s
              <template v-if="v.width"> · {{ v.width }}×{{ v.height }}</template>
              · {{ t('feature.cues') }} {{ v.cues }} · {{ t('feature.voices') }} {{ v.voices }}</div>
            <div class="export-actions">
              <el-button v-if="v.url" link type="primary" size="small" @click="openUrl(v.url)">{{ t('feature.open') }}</el-button>
              <a v-if="v.url" :href="v.url" :download="`成片-${v.asset_id}.mp4`" class="dl">{{ t('feature.download') }}</a>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- 配音与字幕 -->
    <template v-else-if="mode === 'voiceover' && boards.length">
      <div v-if="!cues.length" class="muted">{{ t('feature.noVoice') }}</div>
      <div v-else class="cue-list">
        <div v-for="(cue, i) in cues" :key="i" class="cue-row">
          <span class="cue-no">{{ t('feature.shot') }} {{ cue.shot }}</span>
          <el-tag size="small">{{ cue.speaker }}</el-tag>
          <span class="cue-text">{{ cue.text }}</span>
          <span class="cue-time muted small">{{ srtTime(cue.start) }}</span>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.feature { max-width: 1180px; }
.filters { display: flex; gap: 12px; margin: 4px 0 20px; flex-wrap: wrap; }
.feature-section { margin: 24px 0; }
.feature-section h2 { font-size: 16px; margin: 0 0 14px; }
.count { font-size: 12px; color: var(--color-muted); font-weight: 400; margin-left: 6px; }
.asset-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 14px; }
.asset-card { border: 1px solid var(--color-border); border-radius: 10px; overflow: hidden; background: var(--color-surface); }
.asset-img { width: 100%; height: 110px; display: block; background: #1d2029; }
.asset-placeholder { display: grid; place-items: center; color: #5d6577; }
.asset-name { padding: 8px 10px 2px; font-size: 13px; font-weight: 600; }
.asset-desc { padding: 0 10px 8px; font-size: 11px; color: var(--color-muted); line-height: 1.4;
  max-height: 32px; overflow: hidden; }
.dl { color: var(--color-primary); font-size: 12px; margin-left: 10px; }
.export-list { display: grid; gap: 14px; }
.export-card { display: flex; gap: 18px; border: 1px solid var(--color-border); border-radius: 12px;
  padding: 14px; background: var(--color-surface); flex-wrap: wrap; }
.export-video { width: 220px; max-width: 100%; border-radius: 8px; background: #000; }
.export-meta { flex: 1; min-width: 220px; display: flex; flex-direction: column; gap: 8px; }
.export-title { font-size: 15px; font-weight: 600; display: flex; align-items: center; gap: 8px; }
.export-actions { margin-top: auto; display: flex; align-items: center; }
.small { font-size: 11px; }
.cue-list { display: grid; gap: 8px; }
.cue-row { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border: 1px solid var(--color-border);
  border-radius: 8px; background: var(--color-surface); flex-wrap: wrap; }
.cue-no { font-size: 12px; color: var(--color-muted); min-width: 54px; }
.cue-text { flex: 1; min-width: 160px; }
.cue-time { font-variant-numeric: tabular-nums; }
</style>
