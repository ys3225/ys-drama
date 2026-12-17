import request from './request'

export interface StoryboardCharacterLink {
  character_id: number
  name: string | null
  styling_id: number | null
  styling_name: string | null
}

export interface StoryboardPropLink {
  prop_id: number
  name: string | null
}

export interface Storyboard {
  id: number
  episode_id: number
  storyboard_number: number
  script_scene: number | null
  title: string | null
  location: string | null
  time: string | null
  shot_type: string | null
  angle: string | null
  movement: string | null
  description: string | null
  result: string | null
  atmosphere: string | null
  image_prompt: string | null
  video_prompt: string | null
  bgm_prompt: string | null
  sound_effect: string | null
  duration: number | null
  scene_id: number | null
  scene_name: string | null
  status: string | null
  video_url: string | null
  used_frame_id?: number | null
  is_test?: boolean
  source_seconds?: number | null
  composed_image: string | null
  characters: StoryboardCharacterLink[]
  props: StoryboardPropLink[]
  character_ids: number[]
  prop_ids: number[]
}

export interface StoryboardReview {
  scenes: number[]
  blockers: string[]
  warnings: string[]
  shot_issues?: Record<number, string[]>
}

export function reviewStoryboards(episodeId: number) {
  return request.get<unknown, StoryboardReview>('/storyboards/review', { params: { episode_id: episodeId } })
}

export interface StoryboardUpdatePayload {
  image_prompt?: string
  result?: string
  script_scene?: number | null
  scene_id?: number | null
  title?: string
  description?: string
  video_prompt?: string
  duration?: number
  character_ids?: number[]
  prop_ids?: number[]
}

export interface ShotEdit {
  transition: 'auto' | 'cut' | 'dissolve'
  speech_start?: number | null
  trim_start: number
  trim_end: number
  speed: number
  caption: string
  insert_asset_id?: number | null
  insert_seconds: number
  insert_zoom: number
}

export interface EditPlan {
  preview_only: boolean
  fade_end: boolean
  shots: Record<number, ShotEdit>
  pitch: Record<string, number>
}

export interface EditOptions {
  fps?: number
  speakers: string[]
  takes: { id: number; shot: number; url: string }[]
}

export function editOptions(episodeId: number) {
  return request.get<unknown, EditOptions>(`/compose/episodes/${episodeId}/edit-options`)
}

export interface ComposeResult {
  edit_plan: EditPlan | null
  voiceover: boolean
  asset_id: number
  created_at: string
  url: string
  relative: string
  duration: number
  width: number | null
  height: number | null
  segments: number
  cues: number
  voices: number
  silent_shots: number[]
  short_shots: number[]
  dissolves: number
  missing_storyboards: number[]
  mock_storyboards: number[]
  preview: boolean
  blockers: string[]
}

export interface ComposeState {
  id: number | null
  status: 'processing' | 'failed' | 'completed' | null
  error_msg: string | null
  result: ComposeResult | null
  history: ComposeResult[]
  published_url: string | null
}

/** 读取某集全部分镜（按段落序号升序）。 */
export function listStoryboards(episodeId: number): Promise<Storyboard[]> {
  return request.get<unknown, Storyboard[]>('/storyboards', {
    params: { episode_id: episodeId },
  })
}

export function appendStoryboard(episodeId: number, payload: StoryboardUpdatePayload) {
  return request.post<unknown, Storyboard>('/storyboards', { ...payload, episode_id: episodeId })
}

/** 人工微调单条分镜。 */
export function updateStoryboard(id: number, payload: StoryboardUpdatePayload): Promise<Storyboard> {
  return request.put<unknown, Storyboard>(`/storyboards/${id}`, payload)
}

/** 删除单条分镜。 */
export function deleteStoryboard(id: number): Promise<{ id: number; deleted: boolean }> {
  return request.delete<unknown, { id: number; deleted: boolean }>(`/storyboards/${id}`)
}

/** 提交后台合成，重复请求复用同一在途任务。 */
export function composeEpisode(episodeId: number, voiceover = false, plan?: EditPlan): Promise<{ id: number }> {
  return request.post<unknown, { id: number }>(`/compose/episodes/${episodeId}/jobs`, plan ?? null, { params: { voiceover } })
}

/** 刷新和返回页面后也能看到任务进度、最近一次预览和正式成片。 */
export function getComposeState(episodeId: number): Promise<ComposeState> {
  return request.get<unknown, ComposeState>(`/compose/episodes/${episodeId}/jobs/latest`)
}
