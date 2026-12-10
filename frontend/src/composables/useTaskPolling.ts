import { onUnmounted, ref } from 'vue'

/** 通用任务状态轮询 hook，阶段 4 接入任务接口时使用。 */
export function useTaskPolling<T>(fetcher: () => Promise<T>, intervalMs = 3000) {
  const data = ref<T | null>(null)
  const error = ref('')
  let timer: ReturnType<typeof setInterval> | null = null

  async function poll(): Promise<void> {
    try {
      data.value = await fetcher()
      error.value = ''
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
    }
  }

  function start(): void {
    void poll()
    stop()
    timer = setInterval(() => void poll(), intervalMs)
  }

  function stop(): void {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  onUnmounted(stop)
  return { data, error, start, stop }
}
