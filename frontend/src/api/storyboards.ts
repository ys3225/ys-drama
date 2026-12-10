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
  composed_image: string | null
  characters: StoryboardCharacterLink[]
  props: StoryboardPropLink[]
  character_ids: number[]
  prop_ids: number[]
}

export interface StoryboardUpdatePayload {
  title?: string
  description?: string
  video_prompt?: string
  duration?: number
  character_ids?: number[]
  prop_ids?: number[]
}

export interface ComposeResult {
  url: string
  relative: string
  duration: number
  width: number | null
  height: number | null
  segments: number
  cues: number
  missing_storyboards: number[]
}

/** 读取某集全部分镜（按段落序号升序）。 */
export function listStoryboards(episodeId: number): Promise<Storyboard[]> {
  return request.get<unknown, Storyboard[]>('/storyboards', {
    params: { episode_id: episodeId },
  })
}

/** 人工微调单条分镜。 */
export function updateStoryboard(id: number, payload: StoryboardUpdatePayload): Promise<Storyboard> {
  return request.put<unknown, Storyboard>(`/storyboards/${id}`, payload)
}

/** 删除单条分镜。 */
export function deleteStoryboard(id: number): Promise<{ id: number; deleted: boolean }> {
  return request.delete<unknown, { id: number; deleted: boolean }>(`/storyboards/${id}`)
}

/** 合成该集成片（拼分镜 + 烧字幕）。 */
export function composeEpisode(episodeId: number, attempt = 0): Promise<ComposeResult> {
  return request.post<unknown, ComposeResult>(`/compose/episodes/${episodeId}`, { attempt })
}
