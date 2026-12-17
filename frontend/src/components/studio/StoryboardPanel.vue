<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  ElAlert, ElButton, ElDialog, ElEmpty, ElForm, ElFormItem, ElInput, ElInputNumber,
  ElMessage, ElMessageBox, ElOption, ElSelect, ElTag,
} from 'element-plus'
import ShotReview from './ShotReview.vue'
import { useShotReview } from '@/composables/useShotReview'
import { ArrowLeft, ArrowRight, CircleCheck, Warning, Film, Plus, Clock, Close } from '@element-plus/icons-vue'
import { ElIcon } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useAgentStore } from '@/stores/agent'
import { useDramaStore } from '@/stores/drama'
import { useTaskStore } from '@/stores/task'
import { getAssets, type AssetsResult } from '@/api/assets'
import ModelPicker from './ModelPicker.vue'
import { shotVersions, restoreShots, imageOptions, captureFrame, type ShotVersion } from '@/api/shotVersions'
import {
  appendStoryboard,
  deleteStoryboard,
  updateStoryboard,
  type Storyboard,
} from '@/api/storyboards'

const props = defineProps<{ episodeId: number; requestedShot?: number }>()
const emit = defineEmits<{ (e: 'next'): void; (e: 'prev'): void }>()

const { t } = useI18n()
const agent = useAgentStore()
const store = useDramaStore()
const taskStore = useTaskStore()
const picker = ref<InstanceType<typeof ModelPicker> | null>(null)
const imagePicker = ref<InstanceType<typeof ModelPicker> | null>(null)
const assets = ref<AssetsResult>({ characters: [], scenes: [], props: [] })
const targetDuration = ref<number>()
const updatingResolution = ref(false)
async function setResolution(resolution: string) {
  updatingResolution.value = true
  try {
    await store.updateEpisode(props.episodeId, { resolution })
  } finally {
    updatingResolution.value = false
  }
}
const historyOpen = ref(false)
const versions = ref<ShotVersion[]>([])
const references = ref<Record<number, number[]>>({})
const firstFrames = ref<Record<number, number>>({})
const images = ref<Awaited<ReturnType<typeof imageOptions>>>([])

const capturing = ref(false)
async function saveFrame(board: Storyboard, element: Element | null) {
  if (!(element instanceof HTMLVideoElement) || !board.video_url || capturing.value) return
  element.pause()
  const at = element.ended ? Math.max(0, element.duration - 0.08) : element.currentTime
  capturing.value = true
  try {
    const image = await captureFrame(board.id, board.video_url, at)
    images.value.unshift(image)
    ElMessage.success(t('studio.storyboardPanel.captured', { name: image.name }))
  } finally {
    capturing.value = false
  }
}

async function confirm(message: string) {
  try {
    await ElMessageBox.confirm(message, t('common.tip'), { type: 'warning' })
    return true
  } catch {
    return false
  }
}

async function history() {
  versions.value = await shotVersions(props.episodeId)
  historyOpen.value = true
}

async function restore(id: number) {
  if (blocked.value || !await confirm(t('studio.storyboardPanel.restoreConfirm'))) return
  await restoreShots(id)
  historyOpen.value = false
  await reload()
  await taskStore.load()
}

const { boards, review, loading, errorKey, reload } = useShotReview(props.episodeId)
const shotKey = 'ai-drama:studio:' + props.episodeId + ':shot'
const selected = ref(props.requestedShot || Number(localStorage.getItem(shotKey)))
const index = computed(() => Math.max(0, boards.value.findIndex(item => item.id === selected.value)))
const board = computed(() => boards.value[index.value])
const player = ref<HTMLVideoElement>()
const inspector = ref<HTMLElement>()
const playbackFailed = ref(false)
const filter = ref('all')
const drawer = ref<'list' | 'params' | null>(null)
const reviewOpen = ref(false)
const extraFailed = ref(false)
const pending = ref(new Set<number>())
const blocked = computed(() => loading.value || agent.running || errorKey.value === 'ui.failed')
const issues = (item: Storyboard) => review.value?.shot_issues?.[item.id] ?? []
const flagged = (item: Storyboard) => !!issues(item).length || ['needs_video', 'needs_frame'].includes(item.status ?? '')
const flaggedCount = computed(() => boards.value.filter(flagged).length)
const shown = computed(() => boards.value.filter(item =>
  filter.value === 'all' || (filter.value === 'missing' ? !item.video_url : flagged(item))))
function choose(id: number) {
  selected.value = id
  drawer.value = null
  reviewOpen.value = false
  if (!shown.value.some(item => item.id === id)) filter.value = 'all'
}
function move(delta: number) {
  const item = boards.value[index.value + delta]
  if (item) choose(item.id)
}
function shortcuts(e: KeyboardEvent) {
  if (e.defaultPrevented || document.querySelector('.el-message-box') || editing.value || compare.value.length || historyOpen.value || reviewOpen.value ||
      drawer.value || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey ||
      (e.target as HTMLElement)?.closest('input,textarea,select,video,[contenteditable],.el-overlay,.el-select,.el-input-number')) return
  if (['ArrowLeft','ArrowRight'].includes(e.key)) {
    e.preventDefault()
    move(e.key === 'ArrowLeft' ? -1 : 1)
  }
}
watch(() => board.value?.id, async id => {
  if (!id) return
  selected.value = id
  localStorage.setItem(shotKey, String(id))
  await nextTick()
  inspector.value?.scrollTo(0, 0)
  document.querySelectorAll('.cut[aria-current=true]').forEach(node =>
    node.scrollIntoView({ block: 'nearest', inline: 'nearest' }))
})
watch(() => board.value?.video_url, () => { playbackFailed.value = false })
async function submit(item: Storyboard, action: (shot: Storyboard) => Promise<void>) {
  if (blocked.value || busy(item)) return
  pending.value.add(item.id)
  try { await action(item) } finally { pending.value.delete(item.id) }
}
const compare = ref<Storyboard[]>([])
function seekEdge(event: Event, outgoing: boolean) {
  const clip = event.target as HTMLVideoElement
  if (Number.isFinite(clip.duration)) {
    clip.currentTime = outgoing ? Math.max(0, clip.duration - 0.08) : 0.04
  }
}
const editing = ref<Storyboard | 'new' | null>(null)
const savingShot = ref(false)
function emptyShot() {
  return {
    title: '', description: '', video_prompt: '', duration: 5, image_prompt: '', result: '',
    script_scene: null as number | null, scene_id: null as number | null,
    character_ids: [] as number[], prop_ids: [] as number[],
  }
}
const editForm = ref(emptyShot())

const totalDuration = computed(() =>
  boards.value.reduce((sum, b) => sum + (b.duration ?? 0), 0),
)
const readyCount = computed(() => boards.value.filter((b) => b.video_url).length)

/** 是否有本集分镜正在生成视频（用于禁用按钮与自动刷新） */
function busy(board: Storyboard): boolean {
  return pending.value.has(board.id) || taskStore.tasks.some(
    (item) =>
      taskStore.isActive(item) &&
      item.storyboard_id === board.id,
  )
}

async function runBreak(): Promise<void> {
  if (blocked.value) return
  if (boards.value.length && !await confirm(t('studio.storyboardPanel.replace'))) return
  const ok = await agent.runBreakStoryboards(props.episodeId, picker.value?.current?.id, targetDuration.value)
  if (agent.error) {
    ElMessage.error(agent.error)
    return
  }
  if (ok) {
    await reload()
    if (!errorKey.value) ElMessage.success(t('studio.storyboardPanel.broken', { n: boards.value.length }))
  }
}

async function generateFrame(board: Storyboard) {
  const model = imagePicker.value?.current
  if (!model || !imagePicker.value?.available) return
  if (!board.image_prompt?.trim()) {
    openEdit(board)
    ElMessage.warning(t('studio.storyboardPanel.noImagePrompt'))
    return
  }
  const useBound = model.provider !== 'zhipu'
  const message = useBound ? 'studio.storyboardPanel.frameCost' : 'studio.storyboardPanel.textFrameCost'
  if (!await confirm(t(message, { model: model.model }))) return
  const created = await taskStore.generateImage({
    storyboard_id: board.id, prompt: board.image_prompt.trim(), use_bound_references: useBound,
    config_id: model.id, config_updated_at: model.updated_at,
  })
  if (!created) ElMessage.error(taskStore.error || t('studio.storyboardPanel.submitFailed'))
  else {
    delete firstFrames.value[board.id]
    delete references.value[board.id]
    ElMessage.success(t('studio.storyboardPanel.frameSubmitted', { id: created.id }))
  }
}

async function generateVideo(board: Storyboard): Promise<void> {
  const prompt = board.video_prompt?.trim()
  if (!prompt) {
    ElMessage.warning(t('studio.storyboardPanel.noPrompt'))
    return
  }
  const model = picker.value?.current
  if (!model || !picker.value?.available) return
  if (model.provider === 'zhipu' && ![5, 10].includes(board.duration ?? 5)) {
    ElMessage.warning(t('studio.storyboardPanel.zhipuDuration'))
    return
  }
  if (model.provider === 'ark' && board.duration && (board.duration < 4 || board.duration > 12)) {
    ElMessage.warning(t('studio.storyboardPanel.durationWarning'))
    return
  }
  const drama = store.currentDrama
  const first = firstFrames.value[board.id]
  const refs = (references.value[board.id] ?? []).filter(id => id !== first)
  const useFrame = first !== 0 && !first && !refs.length
  if (model.provider !== 'mock' && !first && !refs.length && (!useFrame || !board.composed_image)
      && !await confirm(t('studio.storyboardPanel.noFrame'))) return
  if (model.provider !== 'mock' && !await confirm(t('ui.cost', { model: model.model }))) return
  const created = await taskStore.generateVideo({
    storyboard_id: board.id,
    prompt,
    duration: board.duration ?? undefined,
    config_id: model.id,
    resolution: store.currentEpisode?.resolution ?? undefined,
    config_updated_at: model.updated_at,
    ratio: drama?.id === store.currentEpisode?.drama_id ? drama?.aspect_ratio ?? undefined : undefined,
    first_frame_asset_id: first || undefined,
    use_storyboard_frame: useFrame,
    reference_asset_ids: refs,
  })
  if (!created) {
    ElMessage.error(taskStore.error || t('studio.storyboardPanel.submitFailed'))
    return
  }
  ElMessage.success(t('studio.storyboardPanel.videoSubmitted', { id: created.id }))
}

function newShot(): void {
  editing.value = 'new'
  editForm.value = emptyShot()
}

function openEdit(board: Storyboard): void {
  editing.value = board
  editForm.value = {
    script_scene: board.script_scene,
    scene_id: board.scene_id,
    image_prompt: board.image_prompt ?? '',
    result: board.result ?? '',
    character_ids: [...board.character_ids],
    prop_ids: [...board.prop_ids],
    title: board.title ?? '',
    description: board.description ?? '',
    video_prompt: board.video_prompt ?? '',
    duration: board.duration ?? 10,
  }
}

async function saveEdit(): Promise<void> {
  if (!editing.value || savingShot.value || blocked.value) return
  if (!editForm.value.video_prompt.trim()) {
    ElMessage.warning(t('studio.storyboardPanel.noPrompt'))
    return
  }
  savingShot.value = true
  try {
    if (editing.value === 'new') {
      const created = await appendStoryboard(props.episodeId, { ...editForm.value })
      choose(created.id)
    }
    else {
      const id = editing.value.id
      await updateStoryboard(id, { ...editForm.value })
      delete firstFrames.value[id]
      delete references.value[id]
    }
    ElMessage.success(t('studio.saved'))
    editing.value = null
    await reload()
  } catch {
    ElMessage.error(t('common.failed'))
  } finally {
    savingShot.value = false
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

async function loadExtras() {
  extraFailed.value = false
  const dramaId = store.currentEpisode?.drama_id
  if (!dramaId) return
  try {
    const [options, data] = await Promise.all([imageOptions(dramaId), getAssets(dramaId)])
    images.value = options
    assets.value = data
  } catch {
    extraFailed.value = true
  }
}
watch(() => taskStore.tasks.filter(item => item.storyboard_id && taskStore.isActive(item)).map(item => item.id),
  (now, before) => {
    if (before.some(id => !now.includes(id))) {
      void reload()
      void loadExtras()
    }
  },
)
onMounted(() => {
  void reload()
  void loadExtras()
  window.addEventListener('keydown', shortcuts)
})
onUnmounted(() => window.removeEventListener('keydown', shortcuts))
</script>

<template>
  <div class="workbench" @keydown.esc="drawer = null">
    <div v-if="errorKey || extraFailed" role="alert" class="line failure">
      {{ t(errorKey || 'ui.unavailable') }}
      <el-button @click="reload(); loadExtras()">{{ t('common.retry') }}</el-button>
    </div>
    <div class="desk">
      <button v-if="drawer" class="scrim" :aria-label="t('ui.close')" @click="drawer = null" />
      <aside class="list" :class="{ open: drawer === 'list' }">
        <div class="line bar">
          <b>{{ t('ui.shots') }}</b><span class="pill">{{ boards.length }}</span><span class="spacer" />
          <el-button link :icon="Clock" :aria-label="t('studio.storyboardPanel.history')" :title="t('studio.storyboardPanel.history')" @click="history" />
          <el-button link :icon="Plus" :aria-label="t('studio.storyboardPanel.new')" :title="t('studio.storyboardPanel.new')" :disabled="blocked" @click="newShot" />
          <el-button class="mobile" link :icon="Close" :aria-label="t('ui.close')" @click="drawer = null" />
        </div>
        <div class="filters">
          <button v-for="(key, i) in ['all','flagged','missing']" :key="key" :aria-pressed="filter === key"
            @click="filter = key">{{ t('ui.' + key) }} {{ [boards.length, flaggedCount, boards.length - readyCount][i] }}</button>
        </div>
        <div class="shot-scroll">
          <p v-if="!shown.length && boards.length" class="muted">{{ t('ui.noResults') }}</p>
          <button v-for="item in shown" :key="item.id" class="cut entry" :aria-current="item.id === board?.id" @click="choose(item.id)">
            <small>{{ String(item.storyboard_number).padStart(2,'0') }}</small>
            <img v-if="item.composed_image" loading="lazy" :src="item.composed_image" alt="">
            <el-icon v-else :size="24"><Film /></el-icon>
            <div class="words">
              <b>{{ item.title || t('studio.storyboardPanel.untitled') }}</b>
              <small>{{ busy(item) ? t('studio.videosPanel.statusSubmitting') : item.shot_type || t(item.video_url ? 'studio.videosPanel.statusCompleted' : 'ui.missing') }} · {{ item.duration }}s</small>
            </div>
            <el-icon v-if="flagged(item)" color="#ffbc58" :aria-label="t('ui.flagged')"><Warning /></el-icon>
            <el-icon v-else-if="item.video_url" color="#65d6b0"><CircleCheck /></el-icon>
          </button>
        </div>
        <div class="line foot">
          <el-button :disabled="blocked" :icon="Plus" @click="newShot">{{ t('studio.storyboardPanel.new') }}</el-button>
          <el-button :disabled="blocked" :loading="agent.running" @click="runBreak">{{ t('studio.storyboardPanel.break') }}</el-button>
        </div>
      </aside>
      <div class="monitor">
        <template v-if="board">
          <div class="bar line">
            <b>{{ t('ui.shot') }} {{ board.storyboard_number }}</b>
            <span class="truncate muted">{{ board.title }}</span><span class="spacer" />
            <el-button v-if="board.video_url && boards[index - 1]?.video_url" size="small"
              @click="player?.pause(); compare = boards.slice(index - 1, index + 1)">{{ t('studio.storyboardPanel.compare') }}</el-button>
          </div>
          <div class="screen">
            <video v-if="board.video_url && !compare.length" ref="player" :key="board.video_url" :src="board.video_url"
              class="preview" controls playsinline preload="metadata" @error="playbackFailed = true" />
            <img v-else-if="board.composed_image" :src="board.composed_image" :alt="t('studio.storyboardPanel.firstFrame')">
            <span v-else>{{ t('ui.noVideo') }}</span>
            <span v-if="playbackFailed" class="failure">{{ t('ui.noMedia') }}</span>
          </div>
          <div class="bar line transport">
            <el-button :icon="ArrowLeft" :disabled="!index" :aria-label="t('common.prev')" @click="move(-1)" />
            {{ index + 1 }} / {{ boards.length }}
            <el-button :icon="ArrowRight" :disabled="index === boards.length-1" :aria-label="t('common.next')" @click="move(1)" />
            <span class="spacer" />
            <el-button v-if="board.video_url" link :loading="capturing" @click="saveFrame(board, player ?? null)">{{ t('studio.storyboardPanel.capture') }}</el-button>
          </div>
        </template>
        <div v-else-if="!loading && !errorKey" class="empty">
          <el-empty :image-size="80" :description="t('studio.storyboardPanel.empty')" />
          <el-button type="primary" :disabled="blocked" @click="newShot">{{ t('studio.storyboardPanel.new') }}</el-button>
        </div>
        <p v-else-if="loading">{{ t('common.loading') }}</p>
      </div>
      <aside class="inspector" :class="{ open: drawer === 'params' }">
        <div class="bar line"><b>{{ t('ui.params') }}</b><span class="spacer" />
          <el-button v-if="board" link type="primary" :disabled="blocked" @click="openEdit(board)">{{ t('common.edit') }}</el-button>
          <el-button v-if="board" link type="danger" :disabled="blocked || busy(board)" @click="remove(board)">{{ t('common.delete') }}</el-button>
          <el-button class="mobile" link :icon="Close" :aria-label="t('ui.close')" @click="drawer = null" />
        </div>
        <div class="params-scroll" ref="inspector">
          <div v-if="board" :key="board.id">
            <h3>{{ board.storyboard_number }}　{{ board.title || t('studio.storyboardPanel.untitled') }}</h3>
            <div class="line">
              <span class="pill">{{ board.duration }} s</span>
              <span v-if="board.script_scene != null" class="pill">S{{ board.script_scene }}</span>
              <span v-if="board.shot_type">{{ board.shot_type }}</span>
              {{ board.scene_name }}
            </div>
            <p class="desc">{{ board.description || t('studio.storyboardPanel.descriptionLabel') }}</p>
            <details v-if="issues(board).length" class="notice">
              <summary>{{ t('ui.flagged') }} · {{ issues(board).length }}</summary>
              <p v-for="issue in issues(board)" :key="issue">{{ issue }}</p>
            </details>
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

        <p v-if="board.result" class="panel-sub">{{ t('studio.storyboardPanel.endState') }} · {{ board.result }}</p>
        <div v-if="board.composed_image" class="frame">
          <a :href="board.composed_image" target="_blank" rel="noopener">
            <img :src="board.composed_image" loading="lazy" :alt="t('studio.storyboardPanel.firstFrame')" />
          </a>
          <small v-if="board.status === 'needs_frame'">{{ t('studio.storyboardPanel.oldFrame') }}</small>
          <small v-else-if="firstFrames[board.id] == null && !references[board.id]?.length && picker?.current?.provider !== 'mock'">
            {{ t('studio.storyboardPanel.autoFrame') }}
          </small>
        </div>
        <div v-if="images.length && picker?.current?.provider !== 'mock'" class="head-actions">
          <el-select v-model="firstFrames[board.id]" filterable clearable :placeholder="t('studio.storyboardPanel.firstFrame')" style="width:100%">
            <el-option :value="0" :label="t('studio.storyboardPanel.skipFrame')" />
            <el-option v-for="img in images" :key="img.id" :value="img.id" :label="img.name">
              <img :src="img.url" width="24" height="24" loading="lazy" /> {{ img.name }}
            </el-option>
          </el-select>
          <el-select v-model="references[board.id]" filterable multiple clearable :placeholder="t('studio.storyboardPanel.references')" style="width:100%">
            <el-option v-for="img in images" :key="img.id" :value="img.id" :label="img.name">
              <img :src="img.url" width="24" height="24" loading="lazy" /> {{ img.name }}
            </el-option>
          </el-select>
        </div>
        <div v-if="firstFrames[board.id]" class="frame">
          <img :src="images.find(img => img.id === firstFrames[board.id])?.url" :alt="t('studio.storyboardPanel.firstFrame')" />
          <small>{{ t('studio.storyboardPanel.manualFrame') }}</small>
        </div>
        <div v-if="board.video_url">
          <div v-if="board.used_frame_id && images.some(img => img.id === board.used_frame_id)" class="frame">
            <img :src="images.find(img => img.id === board.used_frame_id)?.url" :alt="t('studio.storyboardPanel.usedFrame')" />
            <small>{{ t('studio.storyboardPanel.usedFrame') }} · {{ images.find(img => img.id === board.used_frame_id)?.name }}</small>
            <el-button size="small" @click="firstFrames[board.id] = board.used_frame_id; references[board.id] = []">
              {{ t('studio.storyboardPanel.reuseFrame') }}
            </el-button>
          </div>
        </div>
          </div>
          <div class="models">    <small>{{ t('studio.storyboardPanel.frameModel') }}</small>
    <ModelPicker ref="imagePicker" :episode-id="episodeId" kind="image" />
    <small>{{ t('studio.storyboardPanel.videoModel') }}</small>
    <ModelPicker ref="picker" :episode-id="episodeId" kind="video" />
    <div class="head-actions" style="align-items:center">
      <label>{{ t('studio.storyboardPanel.resolution') }}</label>
      <el-select :model-value="store.currentEpisode?.resolution" style="width:110px"
        :disabled="updatingResolution || agent.running" @change="setResolution">
        <el-option v-for="res in ['720p','1080p']" :key="res" :label="res" :value="res" />
      </el-select>
      <label>{{ t('studio.storyboardPanel.target') }}</label>
      <el-input-number v-model="targetDuration" :precision="0" :min="2" :max="3600"
        :disabled="agent.running" :placeholder="t('studio.exportPanel.auto')" />
    </div>
    <small v-if="picker?.current?.provider === 'zhipu' && store.currentEpisode?.resolution === '720p'">
      {{ t('studio.storyboardPanel.resolutionHelp') }}
    </small>
</div>
          <el-button class="mobile" :disabled="blocked" @click="runBreak">{{ t('studio.storyboardPanel.break') }}</el-button>
          <el-button @click="emit('prev')">{{ t('common.prev') }}</el-button>
          <el-button @click="emit('next')">{{ t('common.next') }}</el-button>
        </div>
        <div v-if="board" class="line foot">
          <el-button :disabled="blocked || busy(board) || !imagePicker?.available" @click="submit(board, generateFrame)">
            {{ t('studio.storyboardPanel.makeFrame') }}
          </el-button>
          <el-button class="generate" type="primary" :disabled="blocked || busy(board) || !picker?.available || updatingResolution"
            :loading="busy(board)" @click="submit(board, generateVideo)">
            {{ t(board.video_url ? 'studio.storyboardPanel.regenerate' : 'studio.storyboardPanel.generate') }}
          </el-button>
        </div>
      </aside>
    </div>
    <el-alert
      v-if="agent.error && agent.stage === 'storyboard'"
      :title="agent.error"
      type="error"
      show-icon
      :closable="false"
      class="panel-alert"
    />

    <div v-if="agent.statusLog.length && agent.stage === 'storyboard'" class="status-log">
      <div v-for="(line, index) in agent.statusLog" :key="index" class="status-line">
        · {{ line }}
      </div>
    </div>


    <footer>
      <div class="line">
        <b>{{ t('ui.timeline') }}</b>
        <span class="muted">{{ readyCount }} / {{ boards.length }} · {{ totalDuration }} s</span>
        <span class="spacer" />
        <el-button v-if="review" type="primary" link @click="reviewOpen = true">
          {{ t('ui.check') }} · {{ review.blockers.length + review.warnings.length }}
        </el-button>
      </div>
      <div v-if="boards.length" class="strip">
        <button v-for="item in boards" :key="item.id" class="cut clip" :style="{ flexGrow: item.duration || 1 }"
          :aria-current="item.id === board?.id" :title="item.title || ''" @click="choose(item.id)">
          <img v-if="item.composed_image" loading="lazy" :src="item.composed_image" alt="">
          <span>{{ String(item.storyboard_number).padStart(2,'0') }}</span>
        </button>
      </div>
      <div class="line mobile">
        <el-button @click="drawer = 'list'">{{ t('ui.shots') }}</el-button>
        <el-button type="primary" @click="drawer = 'params'">{{ t('ui.params') }}</el-button>
      </div>
    </footer>
    <el-dialog v-model="reviewOpen" :title="t('ui.check')" width="600px">
      <ShotReview v-if="review" :review="review" @locate="choose" />
    </el-dialog>
    <el-dialog v-model="historyOpen" :title="t('studio.storyboardPanel.history')" width="min(520px, 90%)">
      <el-empty v-if="!versions.length" />
      <p v-for="version in versions" :key="version.id">
        {{ new Date(version.created_at).toLocaleString() }} ·
        {{ t('studio.storyboardPanel.shots', { n: version.count }) }}
        <el-button link type="primary" @click="restore(version.id)">{{ t('studio.storyboardPanel.restore') }}</el-button>
      </p>
    </el-dialog>
    <el-dialog :model-value="compare.length > 0" @close="compare = []" destroy-on-close
      :title="t('studio.storyboardPanel.compare')" width="min(850px, 96%)">
      <div class="comparison">
        <div v-for="(shot, i) in compare" :key="shot.id">
          <strong>#{{ shot.storyboard_number }} · {{ t(i === 0 ? 'studio.storyboardPanel.outgoing' : 'studio.storyboardPanel.incoming') }}</strong>
          <video v-if="shot.video_url" :src="shot.video_url" controls muted preload="auto"
            @loadedmetadata="seekEdge($event, i === 0)" />
          <p>{{ i === 0 ? shot.result || shot.description : shot.image_prompt || shot.description }}</p>
        </div>
      </div>
    </el-dialog>
    <el-dialog :model-value="!!editing" @close="editing = null" :close-on-click-modal="false"
      :close-on-press-escape="!savingShot" :show-close="!savingShot"
      :title="t(editing === 'new' ? 'studio.storyboardPanel.new' : 'studio.storyboardPanel.editTitle')" width="min(640px, 94%)">
      <el-form v-if="editing" label-width="90px" :disabled="savingShot">
        <el-form-item :label="t('studio.storyboardPanel.titleLabel')">
          <el-input v-model="editForm.title" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.scriptScene')">
          <el-select v-model="editForm.script_scene" clearable :value-on-clear="null">
            <el-option v-for="n in review?.scenes" :key="n" :label="'S' + n" :value="n" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.location')">
          <el-select v-model="editForm.scene_id" clearable :value-on-clear="null" filterable>
            <el-option v-for="s in assets.scenes" :key="s.id" :label="[s.location, s.time].filter(Boolean).join(' · ')" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.cast')">
          <el-select v-model="editForm.character_ids" multiple filterable>
            <el-option v-for="c in assets.characters" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.items')">
          <el-select v-model="editForm.prop_ids" multiple filterable>
            <el-option v-for="p in assets.props" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.imagePrompt')">
          <el-input v-model="editForm.image_prompt" type="textarea" :rows="3" maxlength="4000" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.endState')">
          <el-input v-model="editForm.result" type="textarea" :rows="2" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.durationLabel')">
          <el-input-number v-model="editForm.duration" :min="1" :max="60" />
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.descriptionLabel')">
          <el-input v-model="editForm.description" type="textarea" :rows="5" />
          <small>{{ t('studio.storyboardPanel.cutHint') }}</small>
        </el-form-item>
        <el-form-item :label="t('studio.storyboardPanel.promptLabel')">
          <el-input v-model="editForm.video_prompt" type="textarea" :rows="6" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="savingShot" @click="editing = null">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="savingShot" @click="saveEdit">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.head-actions { display: flex; flex-wrap: wrap; gap: 8px; }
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
.comparison { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.comparison video { display: block; width: 100%; height: min(52vh, 480px); background: #151515; margin-top: 8px; }
.frame { display: flex; align-items: center; gap: 12px; margin: 10px 0; color: var(--color-muted); }
.frame img { max-width: 200px; max-height: 156px; border-radius: 6px; }
.desc { margin: 10px 0 0; font-size: 13px; line-height: 1.8; white-space: pre-wrap; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.prompt-box { margin-top: 10px; font-size: 12px; color: var(--color-muted); }
.prompt-box pre { margin: 6px 0 0; white-space: pre-wrap; font-family: inherit; }
.workbench,.monitor,aside { display:flex; flex-direction:column; min-height:0; min-width:0; }
.workbench { height:100%; }
.desk { flex:1; min-height:0; display:grid; grid-template-columns:clamp(268px,21%,332px) 1fr clamp(322px,24%,400px); }
aside,footer { background:var(--color-surface); }
aside { border-right:1px solid var(--color-border); }
.inspector { border-left:1px solid var(--color-border); }
.bar,.foot { padding:10px 16px; min-height:54px; gap:10px; border-bottom:1px solid var(--color-border); }
.bar b { font-size:16px; }
.foot { border-top:1px solid var(--color-border); border-bottom:0; padding:12px; }
.foot .el-button { flex:1; padding:0 8px; }
.shot-scroll,.params-scroll { flex:1; overflow:auto; scrollbar-width:thin; padding:0 10px; }
.params-scroll { padding:16px 18px; overflow-wrap:anywhere; }
.filters { display:flex; gap:2px; background:#101114; border-radius:8px; margin:12px; padding:4px; }
.filters button { flex:1; background:none; border:0; border-radius:5px; padding:6px 2px; color:var(--color-muted); font-size:12px; }
.filters [aria-pressed=true] { background:#30333c; color:white; }
.cut { border:1px solid transparent; background:none; border-radius:8px; }
.cut:hover { background:#292b31; }
.cut[aria-current=true] { border-color:var(--color-primary); background:#342b23; color:var(--color-primary); }
.entry { display:grid; grid-template-columns:20px 55px 1fr 16px; align-items:center; gap:10px; width:100%; text-align:left; padding:8px; min-height:63px; margin-bottom:3px; }
.entry img { width:55px; height:45px; object-fit:cover; border-radius:5px; }
.words { min-width:0; }
.words b,.words small,.truncate { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.words b { font-weight:500; }
.entry small { color:var(--color-muted); font-size:12px; }
.monitor { background:#15161a; }
.monitor .bar { flex-wrap:nowrap; }
.monitor b { white-space:nowrap; }
.monitor .bar .el-button { padding:0 9px; }
.screen,.empty { position:relative; flex:1; min-height:0; display:grid; place-items:center; background:#090a0c; }
.empty { display:flex; flex-direction:column; justify-content:center; padding:16px; }
.screen video,.screen img { position:absolute; width:100%; height:100%; object-fit:contain; }
.screen .failure { position:absolute; }
.params-scroll h3 { margin:0 0 12px; }
.params-scroll .line { color:var(--color-muted); font-size:13px; }
.desc { padding:10px; border:1px solid var(--color-border); border-radius:7px; background:#111216; }
.notice { color:var(--color-primary); font-size:13px; margin:10px 0; }
summary { cursor:pointer; }
.frame img { max-width:80px; max-height:88px; }
.models { border-top:1px solid var(--color-border); padding:14px 0; margin-top:14px; }
.models :deep(.model-picker) { gap:5px; color:var(--color-muted); font-size:12px; }
.models :deep(.model-picker > span:first-child) { display:none; }
.models :deep(.model-picker .el-select) { width:100% !important; }
footer { padding:8px 20px 15px; border-top:1px solid var(--color-border); }
.strip { display:flex; gap:5px; overflow:auto; padding:5px 0; scrollbar-width:thin; }
.clip { flex-basis:0; min-width:62px; height:clamp(54px,9vh,95px); padding:0; overflow:hidden; position:relative; background:#292c33; }
.clip[aria-current=true] { border-width:3px; }
.clip img { width:100%; height:100%; object-fit:cover; }
.clip span { position:absolute; bottom:4px; left:4px; background:#111115ce; border-radius:4px; padding:1px 5px; font-size:11px; }
.mobile,.scrim { display:none; }
@media(max-width:960px) {
  .desk { display:flex; position:relative; }
  .monitor { width:100%; }
  .mobile { display:flex; }
  .scrim { display:block; position:fixed; inset:0; background:#0009; border:none; z-index:10; }
  aside { display:none; position:fixed; z-index:11; inset:auto 0 0; max-height:85dvh; border-radius:16px 16px 0 0; }
  aside.open { display:flex; }
  .bar { padding:5px 12px; gap:6px; }
  .bar b { font-size:14px; }
  footer { padding:4px 12px max(10px,env(safe-area-inset-bottom)); }
  footer .line { gap:6px; font-size:12px; }
  footer .el-button { flex:1; font-size:13px; }
  .clip { min-width:56px; }
  .strip { margin-bottom:6px; }
  .entry { min-height:60px; }
  .filters button { min-height:40px; }
}
@media(max-height:560px) {
  .strip { display:none; }
  footer { padding:4px 12px; }
  footer .line { min-height:27px; }
  .bar { min-height:38px; padding:0 10px; }
}
</style>
