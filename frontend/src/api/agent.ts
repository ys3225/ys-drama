import { streamSse } from '@/composables/useSse'

export interface AgentStreamCallbacks {
  onEvent: (event: string, data: string) => void
  onError?: (error: Error) => void
  signal?: AbortSignal
}

export function rewriteScript(
  episodeId: number,
  callbacks: AgentStreamCallbacks,
  content?: string,
): Promise<void> {
  const body: Record<string, unknown> = { episode_id: episodeId }
  if (content !== undefined) body.content = content
  return streamSse('/api/v1/agent/rewrite-script', body, callbacks)
}

export function extractAssets(
  episodeId: number,
  callbacks: AgentStreamCallbacks,
): Promise<void> {
  return streamSse('/api/v1/agent/extract-assets', { episode_id: episodeId }, callbacks)
}

export function breakStoryboards(
  episodeId: number,
  callbacks: AgentStreamCallbacks,
  videoConfigId?: number,
  targetDuration?: number,
): Promise<void> {
  const body: Record<string, unknown> = { episode_id: episodeId }
  if (targetDuration) body.target_duration = targetDuration
  if (videoConfigId !== undefined) body.video_config_id = videoConfigId
  return streamSse('/api/v1/agent/break-storyboards', body, callbacks)
}
