import request from './request'

/** 人工闸门状态（与该分集当前工作流一致） */
export type WorkflowStatus = 'awaiting_approval' | 'completed' | 'failed'
export type WorkflowDecision = 'approve' | 'reject'

export interface GateNames {
  characters: string[]
  scenes: string[]
  props: string[]
}

export interface GateShot {
  storyboard_id: number
  shot_number: number
  title: string
  script_scene: number | null
  duration: number
}

/** interrupt(payload) 下发给前端审批卡片的内容 */
export interface WorkflowGate {
  stage: string
  label: string
  episode_id: number
  options: string[]
  summary?: string
  preview?: string
  result_preview?: string
  names?: GateNames
  shots?: GateShot[]
  warnings?: string[]
}

export interface WorkflowOutcome {
  thread_id: string
  status: WorkflowStatus
  stage: string
  state: Record<string, unknown>
  interrupt: WorkflowGate | null
  error?: string | null
}

export interface StartWorkflowIn {
  config_id?: number
  content_lang?: string
  target_duration?: number
  video_config_id?: number
}

/**
 * start / resume 会同步跑一轮 Agent（多次模型调用 + 工具落库），
 * 远超默认 30s 请求超时，因此关闭超时并在界面展示进行中状态。
 */
export function startWorkflow(
  episodeId: number,
  payload: StartWorkflowIn = {},
): Promise<WorkflowOutcome> {
  return request.post<unknown, WorkflowOutcome>(
    `/workflows/episodes/${episodeId}/start`,
    payload,
    { timeout: 0 },
  )
}

export function resumeWorkflow(
  episodeId: number,
  action: WorkflowDecision,
  feedback = '',
): Promise<WorkflowOutcome> {
  return request.post<unknown, WorkflowOutcome>(
    `/workflows/episodes/${episodeId}/resume`,
    { action, feedback },
    { timeout: 0 },
  )
}

/** 重试失败阶段；同样会同步跑一轮 Agent，关闭超时 */
export function retryWorkflow(episodeId: number): Promise<WorkflowOutcome> {
  return request.post<unknown, WorkflowOutcome>(
    `/workflows/episodes/${episodeId}/retry`,
    {},
    { timeout: 0 },
  )
}

/** 尚未启动工作流时后端返回 404；silent 避免初始化探测弹出错误提示 */
export function getWorkflow(episodeId: number): Promise<WorkflowOutcome> {
  return request.get<unknown, WorkflowOutcome>(`/workflows/episodes/${episodeId}`, {
    silent: true,
  })
}
