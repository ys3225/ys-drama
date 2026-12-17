import request from './request'

/** 任务状态：processing（排队中）/ submitting（生成中）/ completed / failed */
export interface TaskItem {
  id: number
  type: 'image' | 'video' | null
  status: string | null
  stage: string | null
  provider: string | null
  model: string | null
  prompt: string | null
  drama_id: number | null
  storyboard_id: number | null
  character_id: number | null
  scene_id: number | null
  prop_id: number | null
  styling_id: number | null
  result_url: string | null
  local_path: string | null
  retry_requires_confirmation?: boolean
  error_code: string | null
  error_msg: string | null
  created_at: string
  updated_at: string | null
  completed_at: string | null
}

export interface TaskCreated {
  task: TaskItem
  queued_channel: string
}

export interface TaskMeta {
  queue_enabled: boolean
  providers: string[]
  image_concurrency: number
  video_concurrency: number
  video_poll_ladder: string[]
  active_workers: number
}

export interface CreateImagePayload {
  prompt: string
  config_id?: number
  config_updated_at?: string
  character_id?: number
  styling_id?: number
  scene_id?: number
  prop_id?: number
  storyboard_id?: number
  size?: string
  use_bound_references?: boolean
  reference_asset_ids?: number[]
}

export interface CreateVideoPayload {
  storyboard_id: number
  prompt: string
  config_id?: number
  config_updated_at?: string
  duration?: number
  use_storyboard_frame?: boolean
  first_frame_asset_id?: number
  reference_asset_ids?: number[]
  resolution?: string
  ratio?: string
}

export function getTaskMeta(): Promise<TaskMeta> {
  return request.get<unknown, TaskMeta>('/tasks/meta')
}

export function getTasks(params?: {
  drama_id?: number
  episode_id?: number
  include_active?: boolean
  type?: 'image' | 'video'
  status?: string
  limit?: number
  before_id?: number
}): Promise<TaskItem[]> {
  return request.get<unknown, TaskItem[]>('/tasks', { params })
}

export function getTask(id: number): Promise<TaskItem> {
  return request.get<unknown, TaskItem>(`/tasks/${id}`)
}

export function createImageTask(payload: CreateImagePayload): Promise<TaskCreated> {
  return request.post<unknown, TaskCreated>('/tasks/images', payload)
}

export function createVideoTask(payload: CreateVideoPayload): Promise<TaskCreated> {
  return request.post<unknown, TaskCreated>('/tasks/videos', payload)
}

export function retryTask(id: number, confirmResubmit = false): Promise<TaskCreated> {
  return request.post<unknown, TaskCreated>(`/tasks/${id}/retry`, { confirm_resubmit: confirmResubmit })
}
