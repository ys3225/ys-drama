<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  ElButton, ElDialog, ElForm, ElFormItem, ElIcon, ElInput, ElInputNumber,
  ElMessage, ElOption, ElRadioButton, ElRadioGroup, ElSelect, ElTag,
} from 'element-plus'
import { Document, Film, Grid, Picture, Upload } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { listDramas, type Drama } from '@/api/dramas'
import { listEpisodes, type Episode } from '@/api/episodes'
import {
  commitStoryboardSheet, createImportBatch, getImportBatch, previewStoryboardSheet,
  storyboardTemplateUrl, uploadImportItem,
  type ImportAssetKind, type ImportBatch, type ImportBatchCreate, type ImportItem,
  type ImportMountMode, type ImportTargetMode, type SheetPreview,
} from '@/api/imports'

const VIDEO_EXT = ['mp4', 'mov', 'm4v', 'webm']
const SCRIPT_EXT = ['txt', 'md', 'markdown']
const SHEET_EXT = ['csv', 'xlsx', 'json']
const IMAGE_EXT = ['jpg', 'jpeg', 'png', 'webp']
const MAX_VIDEO = 500 * 1024 * 1024
const MAX_IMAGE = 20 * 1024 * 1024
const MAX_SHEET = 5 * 1024 * 1024

type PickedKind = 'video' | 'script' | 'sheet' | ImportAssetKind

interface PickedFile {
  id: number
  file: File
  kind: PickedKind
  storyboardNumber?: number
  title: string
  progress: number
  status: 'pending' | 'uploading' | 'ok' | 'failed'
  action?: string | null
  detail?: string
  assetName?: string
  preview?: SheetPreview | null
  previewing?: boolean
  previewError?: string
  previewEpisodeId?: number
  showPreview?: boolean
}

const props = defineProps<{ modelValue: boolean; presetDramaId?: number }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'imported', batch: ImportBatch): void
}>()
const { t } = useI18n()
const router = useRouter()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const dramas = ref<Drama[]>([])
const dramaId = ref<number>()
const targetMode = ref<ImportTargetMode>('existing')
const episodes = ref<Episode[]>([])
const episodeMode = ref<'existing' | 'create'>('existing')
const selectedEpisodeId = ref<number>()
const newEpisodeNumber = ref(1)
const episodeTitle = ref('')
const newTitle = ref('')
const aspectRatio = ref<'16:9' | '9:16'>('16:9')
const mountMode = ref<ImportMountMode>('storyboard_append')
const platform = ref('jimeng')
const files = ref<PickedFile[]>([])
const fileInput = ref<HTMLInputElement>()
const uploading = ref(false)
const done = ref(false)
const batch = ref<ImportBatch | null>(null)
const loadingDramas = ref(false)
let nextId = 1

const presetUnlisted = computed(
  () => !!props.presetDramaId && !dramas.value.some((item) => item.id === props.presetDramaId),
)
const targetEpisodeNumber = computed(() => {
  if (targetMode.value === 'new') return newEpisodeNumber.value
  if (episodeMode.value === 'existing') {
    return episodes.value.find((ep) => ep.id === selectedEpisodeId.value)?.episode_number ?? 1
  }
  return newEpisodeNumber.value
})
const targetEpisodeHint = computed(() => {
  if (targetMode.value === 'new') return t('import.willCreateDramaEpisode', { n: newEpisodeNumber.value })
  if (episodeMode.value === 'existing') {
    const ep = episodes.value.find((item) => item.id === selectedEpisodeId.value)
    return t('import.willUseEpisode', { n: ep?.episode_number ?? '?' })
  }
  return t('import.willCreateEpisode', { n: newEpisodeNumber.value })
})
const previewEpisodeId = computed<number | undefined>(() =>
  targetMode.value === 'existing' && episodeMode.value === 'existing' ? selectedEpisodeId.value : undefined,
)
const previewDramaId = computed<number | undefined>(() =>
  targetMode.value === 'existing' ? dramaId.value : undefined,
)
const sheetsInvalid = computed(() =>
  files.value.some((row) => row.kind === 'sheet' && (
    row.previewing || !!row.previewError || !row.preview
    || row.preview.missing_required.length > 0 || row.preview.summary.total === 0
    || row.preview.summary.invalid > 0
  )),
)
const canSubmit = computed(() => {
  if (uploading.value || !files.value.length || sheetsInvalid.value) return false
  return targetMode.value === 'new' ? !!newTitle.value.trim() : !!dramaId.value
})
const okCount = computed(() => files.value.filter((item) => item.status === 'ok').length)
const failedCount = computed(() => files.value.filter((item) => item.status === 'failed').length)
const hasScript = computed(() => files.value.some((item) => item.kind === 'script' && item.status === 'ok'))

watch(visible, (open) => {
  if (open) void init()
})

watch([previewEpisodeId, previewDramaId], () => {
  for (const row of files.value) {
    if (row.kind === 'sheet') void loadSheetPreview(row)
  }
})

watch(dramaId, async (id) => {
  episodes.value = []
  selectedEpisodeId.value = undefined
  if (!id) return
  try {
    const data = await listEpisodes(id)
    if (dramaId.value !== id) return
    episodes.value = data.items
    if (data.items.length) {
      episodeMode.value = 'existing'
      selectedEpisodeId.value = data.items[0].id
    } else {
      episodeMode.value = 'create'
      newEpisodeNumber.value = 1
    }
  } catch {
    episodes.value = []
  }
})

watch(episodeMode, (mode) => {
  if (mode === 'create') {
    newEpisodeNumber.value = episodes.value.reduce((max, ep) => Math.max(max, ep.episode_number), 0) + 1
  }
})

watch(targetMode, async (mode) => {
  if (mode === 'existing' && dramaId.value) {
    try {
      const data = await listEpisodes(dramaId.value)
      if (data.items.length) {
        episodes.value = data.items
        episodeMode.value = 'existing'
        selectedEpisodeId.value = data.items[0].id
      } else {
        episodeMode.value = 'create'
        newEpisodeNumber.value = 1
      }
    } catch {
      // 保留空状态，用户仍可选其他剧
    }
  }
})

async function init(): Promise<void> {
  batch.value = null
  done.value = false
  uploading.value = false
  files.value = []
  episodeTitle.value = ''
  newTitle.value = ''
  aspectRatio.value = '16:9'
  mountMode.value = 'storyboard_append'
  platform.value = 'jimeng'
  dramaId.value = props.presetDramaId ?? dramaId.value
  loadingDramas.value = true
  try {
    const data = await listDramas(1, 100)
    dramas.value = data.items
  } catch {
    dramas.value = []
  } finally {
    loadingDramas.value = false
  }
  if (props.presetDramaId) {
    targetMode.value = 'existing'
    dramaId.value = props.presetDramaId
    await loadEpisodesFor(props.presetDramaId)
  } else if (dramas.value.length) {
    targetMode.value = 'existing'
    const id = dramas.value.some((item) => item.id === dramaId.value)
      ? dramaId.value! : dramas.value[0].id
    dramaId.value = id
    await loadEpisodesFor(id)
  } else {
    targetMode.value = 'new'
    dramaId.value = undefined
  }
}

async function loadEpisodesFor(id: number): Promise<void> {
  try {
    const data = await listEpisodes(id)
    if (dramaId.value !== id) return
    episodes.value = data.items
    if (data.items.length) {
      episodeMode.value = 'existing'
      selectedEpisodeId.value = data.items[0].id
    } else {
      episodeMode.value = 'create'
      newEpisodeNumber.value = 1
    }
  } catch {
    episodes.value = []
  }
}

function inferShotNumber(name: string): number | undefined {
  const stem = name.replace(/\.[^.]+$/, '')
  const patterns = [/(?:shot|镜头|第)\s*0*(\d+)\s*镜?$/i, /(?:shot|镜头)\s*0*(\d+)/i, /^0*(\d+)$/]
  for (const pattern of patterns) {
    const match = stem.match(pattern)
    if (match) {
      const value = Number(match[1])
      if (value > 0) return value
    }
  }
  return undefined
}

function pickFiles(): void {
  if (uploading.value) return
  fileInput.value?.click()
}

function onFilesPicked(event: Event): void {
  const input = event.target as HTMLInputElement
  if (input.files) addFiles(input.files)
  input.value = ''
}

function inferAssetKind(name: string): ImportAssetKind {
  const stem = name.replace(/\.[^.]+$/, '')
  if (/^(role|char|character|角色|人物)/i.test(stem)) return 'character'
  if (/^(scene|场景|地点)/i.test(stem)) return 'scene'
  if (/^(prop|道具)/i.test(stem)) return 'prop'
  return 'character'
}

function kindLabel(kind: PickedKind): string {
  if (kind === 'video') return t('import.kindVideo')
  if (kind === 'script') return t('import.kindScript')
  if (kind === 'sheet') return t('import.kindSheet')
  if (kind === 'character') return t('import.kindCharacter')
  if (kind === 'scene') return t('import.kindScene')
  return t('import.kindProp')
}

async function loadSheetPreview(row: PickedFile): Promise<void> {
  if (row.kind !== 'sheet') return
  row.previewing = true
  row.previewError = ''
  const episodeId = previewEpisodeId.value
  try {
    const data = await previewStoryboardSheet(row.file, {
      episodeId,
      dramaId: previewDramaId.value,
    })
    row.preview = data
    row.previewEpisodeId = episodeId
  } catch (error) {
    row.preview = null
    row.previewError = apiError(error)
  } finally {
    row.previewing = false
  }
}

function addFiles(list: FileList): void {
  for (const file of Array.from(list)) {
    const ext = file.name.split('.').pop()?.toLowerCase() ?? ''
    if (SHEET_EXT.includes(ext)) {
      if (file.size > MAX_SHEET) {
        ElMessage.warning(t('import.tooLargeSheet', { name: file.name }))
        continue
      }
      files.value.push({
        id: nextId++,
        file,
        kind: 'sheet',
        title: '',
        progress: 0,
        status: 'pending',
        preview: null,
        previewing: true,
        previewError: '',
        showPreview: false,
      })
      void loadSheetPreview(files.value[files.value.length - 1])
      continue
    }
    if (IMAGE_EXT.includes(ext)) {
      if (file.size > MAX_IMAGE) {
        ElMessage.warning(t('import.tooLargeImage', { name: file.name }))
        continue
      }
      files.value.push({
        id: nextId++,
        file,
        kind: inferAssetKind(file.name),
        title: '',
        assetName: file.name.replace(/\.[^.]+$/, ''),
        progress: 0,
        status: 'pending',
      })
      continue
    }
    const isScript = SCRIPT_EXT.includes(ext)
    if (!isScript && !VIDEO_EXT.includes(ext)) {
      ElMessage.warning(t('import.unsupported', { name: file.name }))
      continue
    }
    if (!isScript && file.size > MAX_VIDEO) {
      ElMessage.warning(t('import.tooLarge', { name: file.name }))
      continue
    }
    files.value.push({
      id: nextId++,
      file,
      kind: isScript ? 'script' : 'video',
      storyboardNumber: mountMode.value === 'storyboard_replace' && !isScript ? inferShotNumber(file.name) : undefined,
      title: '',
      progress: 0,
      status: 'pending',
    })
  }
}

function removeFile(id: number): void {
  if (uploading.value) return
  files.value = files.value.filter((item) => item.id !== id)
}

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${Math.max(1, Math.round(bytes / 1024))} KB`
}

function apiError(error: unknown): string {
  const err = error as { response?: { data?: { detail?: unknown } }; message?: string }
  const detail = err.response?.data?.detail
  if (typeof detail === 'string') return detail
  return err.message || t('import.failed')
}

function actionLabel(action?: string | null): string {
  if (!action) return ''
  const key = `import.action_${action}`
  const text = t(key)
  return text === key ? action : text
}

function describeItem(item: ImportItem): string {
  const result = item.result ?? {}
  const parts: string[] = []
  if (item.kind === 'script') {
    if (typeof result.chars === 'number') parts.push(t('import.chars', { n: result.chars }))
    if (result.video_stale) parts.push(t('import.staleMarked'))
    return parts.join(' · ')
  }
  if (item.kind === 'storyboard_sheet') {
    return t('import.sheetStats', {
      created: Number(result.created ?? 0),
      updated: Number(result.updated ?? 0),
      unchanged: Number(result.unchanged ?? 0),
    })
  }
  if (item.kind === 'character' || item.kind === 'scene' || item.kind === 'prop') {
    if (result.created) parts.push(t('import.assetCreated'))
    else if (result.image_changed) parts.push(t('import.assetUpdated'))
    else parts.push(t('import.assetAlready'))
    if (result.asset_created === false) parts.push(t('import.reusedAsset'))
    if (Array.isArray(result.bound_storyboards) && result.bound_storyboards.length) {
      parts.push(t('import.boundShots', { list: result.bound_storyboards.join('、') }))
    }
    if (result.previous_image_url) parts.push(t('import.previousImageKept'))
    return parts.join(' · ')
  }
  if (typeof result.storyboard_number === 'number') parts.push(t('import.shotLabel', { n: result.storyboard_number }))
  if (result.reused) parts.push(t('import.reusedAsset'))
  if (typeof result.previous_video_url === 'string' && result.previous_video_url) parts.push(t('import.previousKept'))
  return parts.join(' · ')
}

async function submitRow(batchId: number, row: PickedFile): Promise<void> {
  row.status = 'uploading'
  row.progress = 0
  if (row.kind === 'sheet') {
    if (!row.preview || row.previewEpisodeId !== previewEpisodeId.value) await loadSheetPreview(row)
    const preview = row.preview
    if (!preview || preview.missing_required.length || preview.summary.invalid || !preview.rows.length) {
      throw new Error(t('import.sheetNeedValid'))
    }
    const item = await commitStoryboardSheet(batchId, { filename: row.file.name, rows: preview.rows })
    row.status = 'ok'
    row.action = item.action
    row.detail = describeItem(item)
    return
  }
  const isAsset = row.kind === 'character' || row.kind === 'scene' || row.kind === 'prop'
  const item = await uploadImportItem(batchId, {
    file: row.file,
    kind: row.kind,
    storyboardNumber: row.kind === 'video' && mountMode.value === 'storyboard_replace' ? row.storyboardNumber : undefined,
    title: row.kind === 'video' ? row.title : undefined,
    name: isAsset ? row.assetName : undefined,
    autoBind: isAsset ? true : undefined,
  }, (percent) => { row.progress = percent })
  row.status = 'ok'
  row.action = item.action
  row.detail = describeItem(item)
  if (row.kind === 'video' && typeof item.result?.storyboard_number === 'number') {
    row.storyboardNumber = item.result.storyboard_number
  }
}

async function startImport(): Promise<void> {
  if (uploading.value) return
  if (!files.value.length) {
    ElMessage.warning(t('import.noFiles'))
    return
  }
  if (targetMode.value === 'existing' && !dramaId.value) {
    ElMessage.warning(t('import.noDrama'))
    return
  }
  if (targetMode.value === 'new' && !newTitle.value.trim()) {
    ElMessage.warning(t('import.dramaTitleRequired'))
    return
  }
  if (mountMode.value === 'storyboard_replace') {
    const missing = files.value.find((item) => item.kind === 'video' && !item.storyboardNumber)
    if (missing) {
      ElMessage.warning(t('import.shotRequired', { name: missing.file.name }))
      return
    }
  }
  if (sheetsInvalid.value) {
    ElMessage.warning(t('import.sheetNeedValid'))
    return
  }
  uploading.value = true
  done.value = false
  batch.value = null
  files.value.forEach((item) => {
    item.status = 'pending'
    item.progress = 0
    item.action = null
    item.detail = ''
  })
  try {
    const payload: ImportBatchCreate = {
      target_mode: targetMode.value,
      episode_number: targetEpisodeNumber.value,
      episode_title: episodeTitle.value.trim() || undefined,
      mount_mode: mountMode.value,
      source_platform: platform.value,
    }
    if (targetMode.value === 'existing') {
      payload.drama_id = dramaId.value
      payload.episode_mode = episodeMode.value === 'existing' ? 'existing' : 'create'
    } else {
      payload.drama_title = newTitle.value.trim()
      payload.aspect_ratio = aspectRatio.value
      payload.episode_mode = 'auto'
    }
    const created = await createImportBatch(payload)
    batch.value = created
    for (const row of files.value) {
      try {
        await submitRow(created.id, row)
      } catch (error) {
        row.status = 'failed'
        row.detail = apiError(error)
      }
    }
    const final = await getImportBatch(created.id)
    batch.value = final
    done.value = true
    emit('imported', final)
  } catch (error) {
    ElMessage.error(apiError(error))
  } finally {
    uploading.value = false
  }
}

function close(): void {
  if (uploading.value) return
  visible.value = false
}

function goStudio(): void {
  const current = batch.value
  if (!current) return
  visible.value = false
  void router.push(`/studio/${current.drama_id}/${current.episode_id}`)
}
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="t('import.title')"
    width="min(760px, 95vw)"
    :close-on-click-modal="!uploading"
    :close-on-press-escape="!uploading"
    :show-close="!uploading"
    class="import-dialog"
  >
    <p class="hint">{{ t('import.subtitle') }}</p>
    <el-form label-position="top" :disabled="uploading" @submit.prevent>
      <el-form-item :label="t('import.target')">
        <el-radio-group v-model="targetMode">
          <el-radio-button value="existing">{{ t('import.targetExisting') }}</el-radio-button>
          <el-radio-button value="new">{{ t('import.targetNew') }}</el-radio-button>
        </el-radio-group>
      </el-form-item>

      <template v-if="targetMode === 'existing'">
        <el-form-item :label="t('import.pickDrama')">
          <el-select v-model="dramaId" :loading="loadingDramas" :placeholder="t('import.pickDrama')" style="width: 100%">
            <el-option v-for="item in dramas" :key="item.id" :value="item.id"
              :label="`${item.title}（${item.total_episodes ?? 0} 集）`" />
            <el-option v-if="presetUnlisted" :value="presetDramaId ?? 0" :label="`${t('import.currentDrama')}（#${presetDramaId}）`" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('import.episode')">
          <div class="episode-line">
            <el-radio-group v-model="episodeMode">
              <el-radio-button value="existing" :disabled="!episodes.length">{{ t('import.episodeExisting') }}</el-radio-button>
              <el-radio-button value="create">{{ t('import.episodeCreate') }}</el-radio-button>
            </el-radio-group>
            <el-select v-if="episodeMode === 'existing'" v-model="selectedEpisodeId"
              :placeholder="t('import.episodePick')" style="flex: 1; min-width: 180px">
              <el-option v-for="ep in episodes" :key="ep.id" :value="ep.id"
                :label="`第 ${ep.episode_number} 集 · ${ep.title}`" />
            </el-select>
            <el-input-number v-else v-model="newEpisodeNumber" :min="1" :max="999" controls-position="right"
              style="width: 130px" />
            <span v-if="!episodes.length && targetMode === 'existing'" class="hint">
              {{ t('import.noEpisodes') }}
            </span>
          </div>
        </el-form-item>
        <el-form-item :label="t('import.episodeTitle')">
          <el-input v-model="episodeTitle" :placeholder="t('import.episodeTitlePh')" maxlength="200" />
        </el-form-item>
      </template>

      <template v-else>
        <el-form-item :label="t('import.dramaTitle')">
          <el-input v-model="newTitle" :placeholder="t('import.dramaTitlePh')" maxlength="200" />
        </el-form-item>
        <div class="two-col">
          <el-form-item :label="t('import.ratio')">
            <el-radio-group v-model="aspectRatio">
              <el-radio-button value="16:9">16:9</el-radio-button>
              <el-radio-button value="9:16">9:16</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item :label="t('import.episodeNumber')">
            <el-input-number v-model="newEpisodeNumber" :min="1" :max="999" controls-position="right" />
          </el-form-item>
        </div>
        <el-form-item :label="t('import.episodeTitle')">
          <el-input v-model="episodeTitle" :placeholder="t('import.episodeTitlePh')" maxlength="200" />
        </el-form-item>
      </template>

      <el-form-item :label="t('import.mountMode')">
        <div class="mount-modes">
          <label class="mount-option" :class="{ active: mountMode === 'episode_film' }">
            <input v-model="mountMode" type="radio" value="episode_film">
            <b>{{ t('import.modeFilm') }}</b><small>{{ t('import.modeFilmDesc') }}</small>
          </label>
          <label class="mount-option" :class="{ active: mountMode === 'storyboard_replace' }">
            <input v-model="mountMode" type="radio" value="storyboard_replace">
            <b>{{ t('import.modeReplace') }}</b><small>{{ t('import.modeReplaceDesc') }}</small>
          </label>
          <label class="mount-option" :class="{ active: mountMode === 'storyboard_append' }">
            <input v-model="mountMode" type="radio" value="storyboard_append">
            <b>{{ t('import.modeAppend') }}</b><small>{{ t('import.modeAppendDesc') }}</small>
          </label>
        </div>
      </el-form-item>

      <div class="two-col">
        <el-form-item :label="t('import.platform')">
          <el-select v-model="platform" style="width: 100%">
            <el-option value="jimeng" :label="t('import.platformJimeng')" />
            <el-option value="manual_upload" :label="t('import.platformManual')" />
          </el-select>
        </el-form-item>
        <el-form-item :label="t('import.targetHint')">
          <span class="target-hint">{{ targetEpisodeHint }}</span>
        </el-form-item>
      </div>

      <el-form-item :label="t('import.files')">
        <div class="files-block">
          <div class="files-tools">
            <input ref="fileInput" type="file" multiple hidden
              accept=".mp4,.mov,.m4v,.webm,.txt,.md,.markdown,.csv,.tsv,.xlsx,.json,.jpg,.jpeg,.png,.webp"
              @change="onFilesPicked">
            <el-button :icon="Upload" :disabled="uploading" @click="pickFiles">{{ t('import.pickFiles') }}</el-button>
            <el-button link :disabled="uploading || !files.length" @click="files = []">{{ t('import.clearFiles') }}</el-button>
            <span class="tpl-links">
              <b>{{ t('import.tplTitle') }}：</b>
              <a :href="storyboardTemplateUrl('csv')" download>{{ t('import.tplCsv') }}</a>
              <a :href="storyboardTemplateUrl('xlsx')" download>{{ t('import.tplXlsx') }}</a>
              <a :href="storyboardTemplateUrl('json')" download>{{ t('import.tplJson') }}</a>
            </span>
            <span class="hint">{{ t('import.filesHint') }}</span>
          </div>
          <p v-if="!files.length" class="empty-files">{{ t('import.empty') }}</p>
          <ul v-else class="file-list">
            <li v-for="row in files" :key="row.id" :data-status="row.status">
              <el-icon class="file-icon">
                <component :is="row.kind === 'video' ? Film : row.kind === 'script' ? Document : row.kind === 'sheet' ? Grid : Picture" />
              </el-icon>
              <div class="file-main">
                <div class="file-name">
                  <span class="name" :title="row.file.name">{{ row.file.name }}</span>
                  <el-tag size="small" effect="plain"
                    :type="row.kind === 'video' ? 'primary' : row.kind === 'sheet' ? 'warning' : row.kind === 'script' ? 'success' : 'info'">
                    {{ kindLabel(row.kind) }}
                  </el-tag>
                  <small>{{ formatSize(row.file.size) }}</small>
                </div>

                <div v-if="row.kind === 'character' || row.kind === 'scene' || row.kind === 'prop'" class="file-extra asset-extra">
                  <el-select v-model="row.kind" size="small" class="asset-kind" :disabled="uploading">
                    <el-option value="character" :label="t('import.kindCharacter')" />
                    <el-option value="scene" :label="t('import.kindScene')" />
                    <el-option value="prop" :label="t('import.kindProp')" />
                  </el-select>
                  <el-input v-model="row.assetName" size="small" maxlength="100" class="asset-name"
                    :disabled="uploading" :placeholder="t('import.assetNamePh')" />
                  <span class="hint asset-hint">{{ t('import.assetBindHint') }}</span>
                </div>

                <div v-if="row.kind === 'sheet'" class="sheet-box">
                  <div v-if="row.previewing" class="file-state">{{ t('import.sheetPreviewing') }}</div>
                  <div v-else-if="row.previewError" class="file-state failed">{{ t('import.sheetParseFailed') }}：{{ row.previewError }}</div>
                  <template v-else-if="row.preview">
                    <div v-if="row.preview.missing_required.length" class="file-state failed">
                      {{ t('import.sheetColMissing', { msg: row.preview.missing_required.join('；') }) }}
                    </div>
                    <div class="sheet-summary" :class="{ bad: row.preview.summary.invalid > 0 || !row.preview.summary.total }">
                      <span>{{ t('import.sheetRows', {
                        total: row.preview.summary.total,
                        create: row.preview.summary.create,
                        replace: row.preview.summary.replace,
                        invalid: row.preview.summary.invalid,
                        warnings: row.preview.summary.warnings,
                      }) }}</span>
                      <el-button v-if="row.preview.rows.length" link size="small" @click="row.showPreview = !row.showPreview">
                        {{ row.showPreview ? t('import.sheetHide') : t('import.sheetShow') }}
                      </el-button>
                    </div>
                    <div v-if="row.showPreview && row.preview.rows.length" class="sheet-table-wrap">
                      <table class="sheet-table">
                        <thead>
                          <tr>
                            <th>{{ t('import.sheetRowHead') }}</th>
                            <th>{{ t('import.sheetShotHead') }}</th>
                            <th>{{ t('import.sheetActionHead') }}</th>
                            <th>{{ t('import.sheetResultHead') }}</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr v-for="item in row.preview.rows" :key="item.row" :data-invalid="item.errors.length ? 'true' : undefined">
                            <td>{{ item.row }}</td>
                            <td>{{ item.storyboard_number || '—' }}</td>
                            <td>
                              <el-tag size="small" effect="plain" :type="item.action === 'replace' ? 'warning' : 'success'">
                                {{ item.action === 'replace' ? t('import.sheetActionReplace') : t('import.sheetActionCreate') }}
                              </el-tag>
                            </td>
                            <td>
                              <div class="sheet-title">{{ item.title || '—' }}</div>
                              <div v-for="(msg, i) in item.errors" :key="`e${i}`" class="sheet-msg bad">
                                {{ t('import.sheetErrorsLabel', { msg }) }}
                              </div>
                              <div v-for="(msg, i) in item.warnings" :key="`w${i}`" class="sheet-msg">
                                {{ t('import.sheetWarningsLabel', { msg }) }}
                              </div>
                              <div v-if="(item.unmatched_characters && item.unmatched_characters.length) || (item.unmatched_props && item.unmatched_props.length) || item.unmatched_location" class="sheet-msg">
                                {{ t('import.sheetUnmatched', {
                                  msg: [...(item.unmatched_characters ?? []), ...(item.unmatched_props ?? []), ...(item.unmatched_location ? [item.unmatched_location] : [])].join('、'),
                                }) }}
                              </div>
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>
                  </template>
                </div>

                <div v-if="row.kind === 'video' && mountMode === 'storyboard_replace'" class="file-extra">
                  <span>{{ t('import.shotNo') }}</span>
                  <el-input-number v-model="row.storyboardNumber" :min="1" :max="9999" size="small"
                    controls-position="right" :placeholder="t('import.shotAuto')" :disabled="uploading" />
                </div>
                <div v-if="row.kind === 'video' && mountMode === 'storyboard_append'" class="file-extra">
                  <el-input v-model="row.title" size="small" maxlength="200" :disabled="uploading"
                    :placeholder="t('import.nameOptional')" />
                </div>
                <div v-if="row.status !== 'pending'" class="file-state" :class="row.status">
                  <template v-if="row.status === 'uploading'">
                    {{ row.kind === 'sheet' ? t('import.sheetImporting') : `${t('import.uploading')} ${row.progress}%` }}
                  </template>
                  <template v-else-if="row.status === 'ok'">
                    <b>{{ actionLabel(row.action) }}</b><span v-if="row.detail"> · {{ row.detail }}</span>
                  </template>
                  <template v-else>{{ t('import.failed') }}：{{ row.detail }}</template>
                </div>
              </div>
              <el-button v-if="!uploading" link size="small" @click="removeFile(row.id)">×</el-button>
            </li>
          </ul>
        </div>
      </el-form-item>
    </el-form>

    <section v-if="done && batch" class="result-panel" :data-status="batch.status" role="status">
      <header>
        <b>{{ failedCount ? (okCount ? t('import.partial') : t('import.allFailed')) : t('import.done') }}</b>
        <span>{{ t('import.resultSummary', { ok: okCount, failed: failedCount }) }}</span>
      </header>
      <p v-if="batch.drama">
        {{ t('import.resultTarget', {
          drama: batch.drama.title,
          episode: batch.episode?.episode_number ?? targetEpisodeNumber,
          created: [batch.drama_created ? t('import.newDramaTag') : '', batch.episode_created ? t('import.newEpisodeTag') : ''].filter(Boolean).join(' / '),
        }) }}
      </p>
      <p v-if="hasScript" class="hint">{{ t('import.decomposeHint') }}</p>
    </section>

    <template #footer>
      <el-button :disabled="uploading" @click="close">{{ done ? t('common.close') : t('common.cancel') }}</el-button>
      <el-button v-if="done" @click="goStudio">{{ t('import.goStudio') }}</el-button>
      <el-button v-if="!done" type="primary" :loading="uploading" :disabled="!canSubmit" @click="startImport">
        {{ uploading ? t('import.running') : t('import.start') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.hint { color: var(--color-muted); font-size: 12px; overflow-wrap: anywhere; }
.episode-line { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; width: 100%; }
.two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.target-hint { color: var(--el-color-primary); font-size: 13px; line-height: 32px; }
.mount-modes { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; width: 100%; }
.mount-option { position: relative; display: block; padding: 10px 12px 10px 32px; border: 1px solid var(--color-border);
  border-radius: 10px; cursor: pointer; background: var(--color-surface); }
.mount-option input { position: absolute; left: 12px; top: 13px; }
.mount-option b { display: block; font-size: 13px; font-weight: 600; }
.mount-option small { display: block; margin-top: 4px; color: var(--color-muted); font-size: 11px; line-height: 1.45; }
.mount-option.active { border-color: var(--el-color-primary); }
.files-block { width: 100%; }
.files-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.empty-files { color: var(--color-muted); font-size: 12px; padding: 12px; margin: 8px 0 0; text-align: center;
  border: 1px dashed var(--color-border); border-radius: 8px; width: 100%; }
.file-list { list-style: none; padding: 0; margin: 8px 0 0; display: grid; gap: 8px; width: 100%; max-height: 260px; overflow: auto; }
.file-list li { display: flex; gap: 10px; align-items: flex-start; padding: 10px 12px; border: 1px solid var(--color-border);
  border-radius: 8px; background: var(--color-surface); }
.file-list li[data-status="failed"] { border-color: var(--el-color-danger); }
.file-list li[data-status="ok"] { border-color: var(--el-color-success); }
.file-icon { margin-top: 3px; color: var(--color-primary); flex: none; }
.file-main { flex: 1; min-width: 0; }
.file-name { display: flex; align-items: center; gap: 8px; min-width: 0; }
.file-name .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; font-weight: 600; }
.file-name small { color: var(--color-muted); flex: none; }
.file-extra { display: flex; align-items: center; gap: 8px; margin-top: 6px; font-size: 12px; color: var(--color-muted); }
.file-extra .el-input { max-width: 240px; }
.file-state { margin-top: 6px; font-size: 12px; color: var(--color-muted); overflow-wrap: anywhere; }
.file-state.ok { color: var(--el-color-success); }
.file-state.failed { color: var(--el-color-danger); }
.result-panel { margin-top: 4px; padding: 12px 14px; border-radius: 10px; border: 1px solid var(--color-border); background: var(--color-surface); }
.result-panel header { display: flex; flex-wrap: wrap; gap: 10px; align-items: baseline; }
.result-panel header span { color: var(--color-muted); font-size: 12px; }
.result-panel p { margin: 8px 0 0; font-size: 13px; }
@media (max-width: 640px) { .mount-modes, .two-col { grid-template-columns: minmax(0, 1fr); } }
.tpl-links { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; color: var(--color-muted); }
.tpl-links a { color: var(--el-color-primary); text-decoration: none; }
.tpl-links a:hover { text-decoration: underline; }
.file-list { max-height: 440px; }
.asset-extra { flex-wrap: wrap; }
.asset-kind { width: 92px; flex: none; }
.asset-name { max-width: 180px; }
.asset-hint { flex-basis: 100%; line-height: 1.4; }
.sheet-box { width: 100%; margin-top: 6px; }
.sheet-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 12px; color: var(--color-muted); }
.sheet-summary.bad { color: var(--el-color-danger); }
.sheet-table-wrap { margin-top: 6px; max-height: 220px; overflow: auto; border: 1px solid var(--color-border); border-radius: 8px; }
.sheet-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.sheet-table th, .sheet-table td { padding: 6px 8px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--color-border); }
.sheet-table th { position: sticky; top: 0; background: var(--color-surface); color: var(--color-muted); font-weight: 600; white-space: nowrap; }
.sheet-table tr:last-child td { border-bottom: none; }
.sheet-table tr[data-invalid="true"] td { background: color-mix(in srgb, var(--el-color-danger) 7%, transparent); }
.sheet-title { font-weight: 600; margin-bottom: 2px; }
.sheet-msg { color: var(--color-muted); line-height: 1.45; }
.sheet-msg.bad { color: var(--el-color-danger); }
</style>
