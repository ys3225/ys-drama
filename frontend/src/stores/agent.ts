import { defineStore } from 'pinia'
import { ref } from 'vue'
import { breakStoryboards, extractAssets, rewriteScript, type AgentStreamCallbacks } from '@/api/agent'
import { i18n } from '@/locales'

export const useAgentStore = defineStore('agent', () => {
  const running = ref(false)
  const streamText = ref('')
  const statusLog = ref<string[]>([])
  const error = ref('')
  const activeEpisodeId = ref<number | null>(null)
  const stage = ref<'script' | 'assets' | 'storyboard' | null>(null)
  let controller: AbortController | null = null

  function reset(): void {
    streamText.value = ''
    statusLog.value = []
    error.value = ''
  }

  function handleEvent(event: string, data: string): void {
    if (event === 'node') {
      statusLog.value = [...statusLog.value, data]
    } else if (event === 'token') {
      streamText.value += data
    } else if (event === 'done') {
      statusLog.value = [...statusLog.value, i18n.global.t('studio.agentDone')]
    } else if (event === 'error') {
      error.value = data
    }
  }

  async function run(
    episodeId: number,
    action: NonNullable<typeof stage.value>,
    request: (callbacks: AgentStreamCallbacks) => Promise<void>,
  ): Promise<boolean> {
    controller?.abort()
    const current = new AbortController()
    controller = current
    reset()
    activeEpisodeId.value = episodeId
    stage.value = action
    running.value = true
    try {
      await request({
        signal: current.signal,
        onEvent(event, data) {
          if (controller === current && !current.signal.aborted) handleEvent(event, data)
        },
      })
      return controller === current && !current.signal.aborted && !error.value
    } catch (e) {
      if (controller === current && !current.signal.aborted) {
        error.value = e instanceof Error ? e.message : i18n.global.t('common.failed')
      }
      return false
    } finally {
      if (controller === current) {
        running.value = false
        controller = null
      }
    }
  }

  function runRewrite(episodeId: number, content?: string): Promise<boolean> {
    return run(episodeId, 'script', (callbacks) => rewriteScript(episodeId, callbacks, content))
  }

  function runExtract(episodeId: number): Promise<boolean> {
    return run(episodeId, 'assets', (callbacks) => extractAssets(episodeId, callbacks))
  }

  function runBreakStoryboards(episodeId: number, videoConfigId?: number, targetDuration?: number): Promise<boolean> {
    return run(episodeId, 'storyboard', (callbacks) =>
      breakStoryboards(episodeId, callbacks, videoConfigId, targetDuration),
    )
  }

  function cancel(): void {
    controller?.abort()
    controller = null
    running.value = false
    activeEpisodeId.value = null
    stage.value = null
    reset()
  }

  return {
    running,
    activeEpisodeId,
    stage,
    streamText,
    statusLog,
    error,
    runRewrite,
    runExtract,
    runBreakStoryboards,
    cancel,
  }
})
