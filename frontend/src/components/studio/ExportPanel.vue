<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElAlert, ElButton, ElCheckbox, ElEmpty, ElMessage, ElMessageBox, ElOption, ElSelect } from 'element-plus'
import ShotReview from './ShotReview.vue'
import { useShotReview } from '@/composables/useShotReview'
import { onBeforeRouteLeave } from 'vue-router'
import { useI18n } from '@/composables/useI18n'
import {
  composeEpisode,
  editOptions,
  type EditOptions,
  type EditPlan,
  type ShotEdit,
  getComposeState,
  type ComposeResult,
} from '@/api/storyboards'

const props = defineProps<{ episodeId: number }>()
const { t } = useI18n()

const emit = defineEmits<{ locate: [id: number] }>()
const { boards, review, loading, errorKey, reload } = useShotReview(props.episodeId)
const tests = computed(() => boards.value.filter(b => b.is_test).map(b => b.storyboard_number))
const initial = ref('')
async function canLeave() {
  if (!custom.value || initial.value === JSON.stringify(plan.value)) return true
  try {
    await ElMessageBox.confirm(t('ui.duplicate'), t('common.tip'), { type: 'warning' })
    return true
  } catch { return false }
}
onBeforeRouteLeave(canLeave)
defineExpose({ canLeave })
const composing = ref(false)
const custom = ref(false)
const options = ref<EditOptions>({ speakers: [], takes: [] })
const shotId = ref<number>()
const plan = ref<EditPlan>({ preview_only: true, fade_end: true, shots: {}, pitch: {} })
const activeEdit = computed(() => shotId.value ? plan.value.shots[shotId.value] : undefined)
const takes = computed(() => options.value.takes.filter(take => take.shot === shotId.value))
const selectedTake = computed(() => takes.value.find(take => take.id === activeEdit.value?.insert_asset_id))

function defaultEdit(): ShotEdit {
  return { transition: 'auto', trim_start: 0, trim_end: 0, speed: 1, caption: '', insert_seconds: 2, insert_zoom: 1 }
}

function loadPlan(version?: ComposeResult) {
  const source = version?.edit_plan
  plan.value = {
    preview_only: true,
    fade_end: source?.fade_end ?? true,
    shots: Object.fromEntries(ready.value.map(b => [b.id, { ...defaultEdit(), ...source?.shots[b.id] }])),
    pitch: { ...source?.pitch },
  }
  if (version) voiceover.value = version.voiceover
  shotId.value = ready.value[0]?.id
  initial.value = JSON.stringify(plan.value)
  custom.value = true
}

async function toggleEdit() {
  if (custom.value) {
    if (!await canLeave()) return
    shotId.value = undefined
    custom.value = false
    return
  }
  try {
    options.value = await editOptions(props.episodeId)
    if (!shotId.value) loadPlan()
    else custom.value = true
  } catch (e) {
    ElMessage.error(e instanceof Error ? e.message : t('studio.exportPanel.failed'))
  }
}
const voiceover = ref(false)
const result = ref<ComposeResult | null>(null)
const versions = ref<ComposeResult[]>([])
const publishedUrl = ref<string | null>(null)
const failure = ref('')
const statusKnown = ref(false)
let stopped = false
let timer: ReturnType<typeof setTimeout> | undefined

const ready = computed(() => boards.value.filter((b) => b.video_url))
const missing = computed(() =>
  boards.value.filter((b) => !b.video_url).map((b) => b.storyboard_number),
)
const measured = ref<Record<string, number>>({})
function rememberDuration(e: Event, url: string) {
  const video = e.target as HTMLVideoElement
  if (Number.isFinite(video.duration)) measured.value[url] = video.duration
}
const totalDuration = computed(() => {
  const fps = options.value.fps ?? 24
  let frames = 0
  for (const [index, b] of ready.value.entries()) {
    const edit = custom.value ? plan.value.shots[b.id] : undefined
    const source = measured.value[b.video_url!] ?? b.source_seconds ?? b.duration ?? 0
    const kept = Math.round(source * fps) - Math.round((edit?.trim_start || 0) * fps)
      - Math.round((edit?.trim_end || 0) * fps)
    frames += Math.max(0, Math.round(kept / (edit?.speed || 1)))
    if (index && ready.value[index - 1].storyboard_number + 1 === b.storyboard_number
      && (edit?.transition === 'dissolve' || ((edit?.transition ?? 'auto') === 'auto'
        && b.description?.trimStart().startsWith('【叠化】')))) frames -= Math.round(fps * 0.25)
  }
  return Math.max(0, frames / fps).toFixed(1)
})
const canCompose = computed(() => statusKnown.value && review.value != null && ready.value.length > 0 && !composing.value && !loading.value)

function versionLabel(version: ComposeResult): string {
  const kind = t(version.preview ? 'studio.exportPanel.previewLabel' : 'studio.exportPanel.finalLabel')
  return `${kind} · ${new Date(version.created_at).toLocaleString()} · #${version.asset_id}`
}

function selectVersion(id: number): void {
  result.value = versions.value.find((version) => version.asset_id === id) ?? result.value
}

async function compose(): Promise<void> {
  if (!canCompose.value) return
  composing.value = true
  failure.value = ''
  try {
    await composeEpisode(props.episodeId, voiceover.value, custom.value ? plan.value : undefined)
    if (custom.value) initial.value = JSON.stringify(plan.value)
    if (!stopped) await refresh()
  } catch (e) {
    // 提交超时也可能已经入队，重新查询确认后才开放下一次提交。
    statusKnown.value = false
    composing.value = false
    failure.value = e instanceof Error ? e.message : t('studio.exportPanel.failed')
  }
}

async function refresh(): Promise<void> {
  try {
    const state = await getComposeState(props.episodeId)
    if (stopped) return
    statusKnown.value = true
    const wasComposing = composing.value
    versions.value = state.history
    if (!result.value || state.status === 'completed') result.value = state.result
    publishedUrl.value = state.published_url
    failure.value = state.error_msg || ''
    composing.value = state.status === 'processing'
    if (composing.value) {
      timer = setTimeout(() => void refresh(), 2000)
    } else if (wasComposing && state.status === 'completed' && state.result) {
      if (!state.result.preview) {
        ElMessage.success(t('studio.exportPanel.composed', {
          duration: state.result.duration.toFixed(1),
          cues: state.result.cues,
        }))
      }
      await reload()
    }
  } catch (e) {
    statusKnown.value = false
    composing.value = false
    failure.value = e instanceof Error ? e.message : t('studio.exportPanel.failed')
  }
}

onMounted(() => {
  void reload()
  void refresh()
})

onUnmounted(() => {
  stopped = true
  clearTimeout(timer)
})
</script>

<template>
  <div class="delivery">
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
        {{ composing ? t('studio.exportPanel.composing') :
          t(!review || review.blockers.length || tests.length || missing.length || (custom && plan.preview_only) ? 'studio.exportPanel.renderPreview' : 'studio.exportPanel.compose') }}
      </el-button>
    </div>

    <div class="delivery-grid">
      <div class="checks">
        <section>
          <div class="line">
            <h3>{{ t('ui.check') }}</h3><span class="spacer" />
            <el-button :loading="loading" :disabled="composing" @click="reload">{{ t('ui.recheck') }}</el-button>
          </div>
          <div v-if="errorKey" role="alert" class="failure">
            {{ t(errorKey) }}
            <div v-if="errorKey === 'ui.verify'">{{ t('ui.offline') }}</div>
          </div>
          <template v-else-if="review">
            <p v-if="!missing.length && !tests.length && !review.blockers.length" class="passed">✓ {{ t('ui.pass') }}</p>
            <p v-if="tests.length" class="notice">{{ t('ui.preview') }} · {{ t('studio.exportPanel.mockShots', { list: tests.join(', ') }) }}</p>
            <ShotReview :review="review" @locate="emit('locate', $event)" />
          </template>
    <el-alert
      v-if="!loading && !errorKey && missing.length"
      :title="t('studio.exportPanel.missingAlert', { list: missing.join(', ') })"
      type="warning"
      show-icon
      :closable="false"
      class="panel-alert"
    />
    <el-alert
      v-if="!loading && !errorKey && !boards.length"
      :title="t('studio.exportPanel.empty')"
      type="info"
      show-icon
      :closable="false"
      class="panel-alert"
    />

    <el-alert v-if="failure" :title="failure" type="error" show-icon :closable="false" class="panel-alert">
      <el-button v-if="!statusKnown" link @click="refresh">{{ t('common.refresh') }}</el-button>
    </el-alert>
    <el-alert
      v-if="composing"
      :title="t('studio.exportPanel.running')"
      type="info"
      show-icon
      :closable="false"
      class="panel-alert"
    />
        </section>
        <section>
    <el-checkbox v-model="voiceover" :disabled="composing">
      {{ t('studio.exportPanel.voiceover') }}
    </el-checkbox>
    <p class="panel-sub">{{ t('studio.exportPanel.voiceHint') }}</p>
    <el-button link type="primary" :disabled="!canCompose && !custom || composing" @click="toggleEdit">
      {{ t(custom ? 'studio.exportPanel.closeEdit' : 'studio.exportPanel.edit') }}
    </el-button>
    <template v-if="custom">
      <video v-for="b in ready.filter(item => !item.source_seconds && !measured[item.video_url!])"
        :key="b.video_url!" hidden preload="metadata" :src="b.video_url!"
        @loadedmetadata="rememberDuration($event, b.video_url!)" />
    </template>
    <fieldset v-if="custom" class="editor" :disabled="composing">
      <div class="actions">
        <label><input v-model="plan.preview_only" type="checkbox" /> {{ t('studio.exportPanel.previewOnly') }}</label>
        <label><input v-model="plan.fade_end" type="checkbox" /> {{ t('studio.exportPanel.fadeEnd') }}</label>
        <button v-if="result?.edit_plan" @click="loadPlan(result)">{{ t('studio.exportPanel.usePlan') }}</button>
        <button @click="loadPlan()">{{ t('studio.exportPanel.resetEdit') }}</button>
      </div>
      <div v-if="activeEdit" class="controls">
        <label>{{ t('studio.exportPanel.shot') }}
          <select v-model="shotId">
            <option v-for="b in ready" :key="b.id" :value="b.id">#{{ b.storyboard_number }} {{ b.title }}</option>
          </select>
        </label>
        <label>{{ t('studio.exportPanel.transition') }}
          <select v-model="activeEdit.transition">
            <option v-for="mode in ['auto','cut','dissolve']" :key="mode" :value="mode">
              {{ t('studio.exportPanel.' + mode) }}
            </option>
          </select>
        </label>
        <label>{{ t('studio.exportPanel.trimStart') }}
          <input v-model.number="activeEdit.trim_start" type="number" min="0" step="0.05" />
        </label>
        <label>{{ t('studio.exportPanel.trimEnd') }}
          <input v-model.number="activeEdit.trim_end" type="number" min="0" step="0.05" />
        </label>
        <label>{{ t('studio.exportPanel.speed') }}
          <input v-model.number="activeEdit.speed" type="number" min="0.65" max="1.5" step="0.01" />
        </label>
        <label>{{ t('studio.exportPanel.speech') }}
          <input type="number" min="0" max="60" step="0.05" :value="activeEdit.speech_start"
            :placeholder="t('studio.exportPanel.auto')"
            @input="activeEdit.speech_start = ($event.target as HTMLInputElement).valueAsNumber || (($event.target as HTMLInputElement).value ? 0 : null)" />
        </label>
        <label class="wide">{{ t('studio.exportPanel.bridge') }}
          <input v-model="activeEdit.caption" maxlength="48" />
        </label>
        <label v-if="takes.length">{{ t('studio.exportPanel.insert') }}
          <select v-model="activeEdit.insert_asset_id">
            <option :value="undefined">—</option>
            <option v-for="take in takes" :key="take.id" :value="take.id">#{{ take.id }}</option>
          </select>
        </label>
        <template v-if="selectedTake">
          <label>{{ t('studio.exportPanel.length') }}
            <input v-model.number="activeEdit.insert_seconds" type="number" min="0.5" max="10" step="0.1" />
          </label>
          <label>{{ t('studio.exportPanel.zoom') }}
            <input v-model.number="activeEdit.insert_zoom" type="number" min="1" max="2.5" step="0.05" />
          </label>
          <video :src="selectedTake.url" controls muted preload="metadata" />
        </template>
      </div>
      <div v-if="voiceover && options.speakers.length">
        <p>{{ t('studio.exportPanel.pitch') }}</p>
        <div class="controls">
          <label v-for="name in options.speakers" :key="name">{{ name }}
            <input v-model.number="plan.pitch[name]" type="number" min="0.8" max="1.2" step="0.005" placeholder="1" />
          </label>
        </div>
      </div>
    </fieldset>
        </section>
        <section v-if="versions.length">
          <h3>{{ t('studio.exportPanel.history') }}</h3>
          <div class="records">
            <div v-for="v in versions" :key="v.asset_id" class="line">
              <button :aria-current="v.asset_id === result?.asset_id" @click="selectVersion(v.asset_id)">{{ versionLabel(v) }}</button>
              <span class="spacer" /><a :href="v.url" download>{{ t(v.preview ? 'studio.exportPanel.downloadPreview' : 'studio.exportPanel.download') }}</a>
            </div>
          </div>
        </section>
      </div>
      <section class="viewer">
    <div v-if="result" class="result">
      <div v-if="versions.length > 1" class="version-picker">
        <label for="compose-version">{{ t('studio.exportPanel.history') }}</label>
        <el-select
          id="compose-version"
          :model-value="result.asset_id"
          @change="selectVersion"
        >
          <el-option
            v-for="version in versions"
            :key="version.asset_id"
            :value="version.asset_id"
            :label="versionLabel(version)"
          />
        </el-select>
      </div>
      <video :src="result.url" class="player" controls playsinline preload="metadata" />
      <el-alert
        v-if="result.preview"
        :title="t('studio.exportPanel.preview')"
        :description="result.blockers?.join(' · ')"
        type="warning"
        show-icon
        :closable="false"
        class="panel-alert"
      >
        <div v-if="result.mock_storyboards.length">
          {{ t('studio.exportPanel.mockShots', { list: result.mock_storyboards.join(', ') }) }}
        </div>
        <div v-if="result.missing_storyboards.length">
          {{ t('studio.exportPanel.composedWithMissing', {
            segments: result.segments, list: result.missing_storyboards.join(', '),
          }) }}
        </div>
      </el-alert>
      <el-alert v-if="result.silent_shots?.length" type="warning" :closable="false"
        :title="t('studio.exportPanel.silent', { list: result.silent_shots.join(', ') })" />
      <el-alert v-if="result.short_shots?.length" type="warning" :closable="false"
        :title="t('studio.exportPanel.short', { list: result.short_shots.join(', ') })" />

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
        <span v-if="result.voices">· {{ t('studio.exportPanel.voices', { n: result.voices }) }}</span>
        <span v-if="result.dissolves">· {{ t('studio.exportPanel.dissolves', { n: result.dissolves }) }}</span>
        <span v-if="result.cues">· {{ t('studio.exportPanel.cues', { n: result.cues }) }}</span>
      </div>
      <a :href="result.url" download class="download">
        {{ t(result.preview ? 'studio.exportPanel.downloadPreview' : 'studio.exportPanel.download') }}
      </a>
    </div>
    <el-empty v-else-if="!publishedUrl" :description="t(composing ? 'studio.exportPanel.working' : 'studio.exportPanel.history')" />
    <a v-if="publishedUrl && publishedUrl !== result?.url" :href="publishedUrl"
      class="published" target="_blank" rel="noopener">
      {{ t('studio.exportPanel.published') }}
    </a>
      </section>
    </div>
  </div>
</template>

<style scoped>
.delivery { max-width:1248px; margin:auto; }
.delivery-grid { display:grid; grid-template-columns:1.07fr 1fr; gap:22px; align-items:start; margin-top:22px; }
.checks > section > .line:first-child { margin-bottom:12px; }
.checks { display:grid; gap:16px; min-width:0; grid-column:2; }
.viewer { grid-column:1; grid-row:1; position:sticky; top:0; }
section { min-width:0; border-radius:14px; background:var(--color-surface); border:1px solid var(--color-border); padding:20px; }
h3 { margin:0; font-size:17px; }
.passed { color:#50c99b; }
.notice { color:var(--color-primary); }
.records { max-height:215px; overflow:auto; margin-top:12px; }
.records .line { padding:12px 0; border-top:1px solid var(--color-border); font-size:13px; }
.records button { background:none; border:none; padding:0; }
.records button[aria-current=true] { color:var(--color-primary); }
@media(max-width:860px) {
  .delivery-grid { display:flex; flex-direction:column; }
  section,.checks { width:100%; padding:14px; }
  .checks { padding:0; }
  .viewer { position:static; }
}

.editor { min-width: 0; margin: 12px 0; padding: 16px; font-size: 13px; border: 1px solid var(--el-border-color); border-radius: 10px; }
.actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.controls { margin-top: 12px; display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); }
.controls label { display: grid; gap: 6px; align-content: start; min-width: 0; }
.controls .wide { grid-column: 1 / -1; }
.controls input, .controls select, .actions button { min-width: 0; padding: 7px; color: inherit; background: var(--el-bg-color); border: 1px solid var(--el-border-color); border-radius: 5px; }
.controls video { width: 100%; }
.actions button { cursor: pointer; color: var(--el-color-primary); }
h2 { margin: 0; font-size: 20px; }
.panel-head { display: flex; flex-wrap:wrap; align-items: flex-start; justify-content: space-between; gap: 16px; }
.panel-sub { margin: 6px 0 0; font-size: 12px; color: var(--color-muted); }
.panel-alert { margin: 12px 0; }
.result { margin:0; }
.version-picker { display: flex; align-items: center; gap: 12px; max-width: 480px; margin-bottom: 12px; }
.version-picker label { flex-shrink: 0; font-size: 13px; }
.player { display: block; width:100%; height: min(53vh,560px); object-fit:contain; border-radius: 8px; background: #000; }
.meta { margin-top: 8px; font-size: 12px; color: var(--color-muted); display: flex; flex-wrap: wrap; gap: 6px; }
.download { display: inline-block; margin-top: 10px; font-size: 13px; color: var(--color-primary, #409eff); }
.published { display: block; margin: 14px 0; text-align: center; }
</style>
