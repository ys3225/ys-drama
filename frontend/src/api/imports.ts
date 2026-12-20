import type { AxiosProgressEvent } from 'axios'
import request from './request'

export type ImportTargetMode = 'existing' | 'new'
export type ImportEpisodeMode = 'auto' | 'existing' | 'create'
export type ImportMountMode = 'episode_film' | 'storyboard_replace' | 'storyboard_append'
export type ImportAssetKind = 'character' | 'scene' | 'prop'
export type ImportItemKind = 'video' | 'script' | ImportAssetKind | 'storyboard_sheet'

export interface ImportBatchCreate {
  target_mode: ImportTargetMode
  drama_id?: number
  drama_title?: string
  description?: string
  aspect_ratio?: '16:9' | '9:16'
  episode_number?: number
  episode_title?: string
  episode_mode?: ImportEpisodeMode
  mount_mode: ImportMountMode
  source_platform?: string
}

export interface ImportItem {
  id: number
  kind: ImportItemKind
  filename: string | null
  status: 'ok' | 'failed'
  action: string | null
  asset_id: number | null
  storyboard_id: number | null
  episode_id: number | null
  error_msg: string | null
  result: Record<string, unknown> | null
  created_at: string
}

export interface ImportBatch {
  id: number
  drama_id: number
  episode_id: number
  target_mode: ImportTargetMode
  episode_mode: ImportEpisodeMode
  mount_mode: ImportMountMode
  source_platform: string | null
  drama_created: boolean
  episode_created: boolean
  status: 'open' | 'completed' | 'partial' | 'failed'
  summary: { ok?: number; failed?: number; total?: number }
  drama: { id: number; title: string; aspect_ratio: string | null; total_episodes: number | null } | null
  episode: {
    id: number
    episode_number: number
    title: string
    video_url: string | null
    status: string | null
    video_stale: boolean
    script_chars: number
  } | null
  items: ImportItem[]
  created_at: string
  updated_at: string
}

export interface ImportItemUpload {
  file: File
  kind: 'video' | 'script' | ImportAssetKind
  storyboardNumber?: number
  title?: string
  sourceRef?: string
  name?: string
  description?: string
  autoBind?: boolean
  storyboardNumbers?: string
  sceneTime?: string
}

export interface SheetPreviewRow {
  row: number
  storyboard_number: number
  script_scene?: number | null
  title?: string | null
  location?: string | null
  time?: string | null
  shot_type?: string | null
  angle?: string | null
  movement?: string | null
  description?: string | null
  video_prompt?: string | null
  image_prompt?: string | null
  atmosphere?: string | null
  bgm_prompt?: string | null
  sound_effect?: string | null
  result?: string | null
  duration?: number | null
  character_names?: string[]
  prop_names?: string[]
  errors: string[]
  warnings: string[]
  exists?: boolean
  action?: 'replace' | 'create'
  unmatched_characters?: string[]
  unmatched_props?: string[]
  unmatched_location?: string | null
}

export interface SheetPreview {
  filename: string
  format: string
  columns: { key: string; header: string }[]
  unknown_columns: string[]
  missing_required: string[]
  rows: SheetPreviewRow[]
  error: string | null
  summary: {
    total: number
    valid: number
    invalid: number
    warnings: number
    create: number
    replace: number
  }
}

export interface SheetCommitPayload {
  filename: string
  rows: SheetPreviewRow[]
  mode?: 'upsert'
}

export const createImportBatch = (payload: ImportBatchCreate) =>
  request.post<unknown, ImportBatch>('/imports/batches', payload)

export const getImportBatch = (batchId: number) =>
  request.get<unknown, ImportBatch>(`/imports/batches/${batchId}`)

export const uploadImportItem = (
  batchId: number,
  payload: ImportItemUpload,
  onProgress?: (percent: number) => void,
) => {
  const form = new FormData()
  form.append('file', payload.file, payload.file.name)
  form.append('kind', payload.kind)
  if (payload.storyboardNumber) form.append('storyboard_number', String(payload.storyboardNumber))
  if (payload.title?.trim()) form.append('title', payload.title.trim())
  if (payload.sourceRef?.trim()) form.append('source_ref', payload.sourceRef.trim())
  if (payload.name?.trim()) form.append('name', payload.name.trim())
  if (payload.description?.trim()) form.append('description', payload.description.trim())
  if (payload.autoBind !== undefined) form.append('auto_bind', payload.autoBind ? 'true' : 'false')
  if (payload.storyboardNumbers?.trim()) form.append('storyboard_numbers', payload.storyboardNumbers.trim())
  if (payload.sceneTime?.trim()) form.append('scene_time', payload.sceneTime.trim())
  return request.post<unknown, ImportItem>(`/imports/batches/${batchId}/items`, form, {
    silent: true,
    timeout: 0,
    onUploadProgress: (event: AxiosProgressEvent) => {
      if (event.total && onProgress) onProgress(Math.round((event.loaded / event.total) * 100))
    },
  })
}

/** 解析并校验分镜表，不写库；可带目标分集用于标注「新建 / 覆盖」。 */
export const previewStoryboardSheet = (
  file: File,
  target?: { episodeId?: number; dramaId?: number },
) => {
  const form = new FormData()
  form.append('file', file, file.name)
  if (target?.episodeId) form.append('episode_id', String(target.episodeId))
  if (target?.dramaId) form.append('drama_id', String(target.dramaId))
  return request.post<unknown, SheetPreview>('/imports/storyboards/preview', form, {
    silent: true,
    timeout: 0,
  })
}

/** 提交已预览的分镜表：同镜号覆盖文本（保留旧视频），新镜号追加。 */
export const commitStoryboardSheet = (batchId: number, payload: SheetCommitPayload) =>
  request.post<unknown, ImportItem>(`/imports/batches/${batchId}/storyboards`, payload, {
    silent: true,
    timeout: 0,
  })

/** 模板下载地址（后端返回附件，直接走浏览器下载）。 */
export const storyboardTemplateUrl = (format: 'csv' | 'xlsx' | 'json' = 'csv') =>
  `/api/v1/imports/templates/storyboards?format=${format}`
