import { defineStore } from 'pinia'
import { ref } from 'vue'
import { breakStoryboards, extractAssets, rewriteScript } from '@/api/agent'
import { i18n } from '@/locales'

export const useAgentStore = defineStore('agent', () => {
  const running = ref(false)
  const streamText = ref('')
  const statusLog = ref<string[]>([])
  const error = ref('')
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

  async function runRewrite(episodeId: number, content?: string): Promise<string> {
    reset()
    running.value = true
    controller = new AbortController()
    try {
      await rewriteScript(episodeId, { onEvent: handleEvent, signal: controller.signal }, content)
      return streamText.value
    } catch (e) {
      if ((e as Error).name !== 'AbortError') {
        error.value = (e as Error).message
      }
      return streamText.value
    } finally {
      running.value = false
      controller = null
    }
  }

  async function runExtract(episodeId: number): Promise<void> {
    reset()
    running.value = true
    controller = new AbortController()
    try {
      await extractAssets(episodeId, { onEvent: handleEvent, signal: controller.signal })
    } catch (e) {
      if ((e as Error).name !== 'AbortError') {
        error.value = (e as Error).message
      }
    } finally {
      running.value = false
      controller = null
    }
  }

  async function runBreakStoryboards(episodeId: number, videoConfigId?: number): Promise<void> {
    reset()
    running.value = true
    controller = new AbortController()
    try {
      await breakStoryboards(
        episodeId,
        { onEvent: handleEvent, signal: controller.signal },
        videoConfigId,
      )
    } catch (e) {
      if ((e as Error).name !== 'AbortError') {
        error.value = (e as Error).message
      }
    } finally {
      running.value = false
      controller = null
    }
  }

  function cancel(): void {
    controller?.abort()
  }

  return {
    running,
    streamText,
    statusLog,
    error,
    runRewrite,
    runExtract,
    runBreakStoryboards,
    cancel,
  }
})
