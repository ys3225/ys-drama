import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  createImageTask,
  createVideoTask,
  getTaskMeta,
  getTasks,
  retryTask,
  type CreateImagePayload,
  type CreateVideoPayload,
  type TaskCreated,
  type TaskItem,
  type TaskMeta,
} from '@/api/tasks'

/** 未完成状态：只要还有这些状态的任务，就继续轮询 */
const ACTIVE = new Set(['processing', 'submitting'])

export const useTaskStore = defineStore('task', () => {
  const tasks = ref<TaskItem[]>([])
  const meta = ref<TaskMeta | null>(null)
  const loading = ref(false)
  const error = ref('')
  let timer: ReturnType<typeof setInterval> | null = null
  let pollDramaId: number | undefined
  let pollEpisodeId: number | undefined
  let revision = 0
  // 切集后丢弃上一页的响应，同一页并行提交的多个镜头仍可分别返回。
  let view = 0
  let fetching = false
  const paused = ref(false)

  function readTasks() {
    return getTasks({ drama_id: pollDramaId, episode_id: pollEpisodeId, limit: 50, include_active: true })
  }

  const activeCount = computed(() => tasks.value.filter((t) => isActive(t)).length)

  function isActive(task: TaskItem): boolean {
    return ACTIVE.has(task.status ?? '')
  }

  async function load(): Promise<void> {
    if (paused.value || !pollEpisodeId) return
    const current = ++revision
    loading.value = true
    try {
      const fresh = await readTasks()
      if (current !== revision) return
      tasks.value = fresh
      if (fresh.some(isActive)) ensurePolling()
      error.value = ''
    } catch (e) {
      if (current === revision) error.value = e instanceof Error ? e.message : String(e)
    } finally {
      if (current === revision) loading.value = false
    }
  }

  async function loadMeta(): Promise<void> {
    const page = view
    try {
      const result = await getTaskMeta()
      if (view === page) meta.value = result
    } catch {
      if (view === page) meta.value = null
    }
  }

  async function submit(send: () => Promise<TaskCreated>): Promise<TaskItem | null> {
    const page = view
    error.value = ''
    try {
      const { task } = await send()
      if (page !== view || !pollEpisodeId || task.drama_id !== pollDramaId) return task
      revision++
      loading.value = false
      tasks.value = [task, ...tasks.value.filter(t => t.id !== task.id)]
      ensurePolling()
      return task
    } catch (e) {
      if (page === view) error.value = extractMessage(e)
      return null
    }
  }

  function generateImage(payload: CreateImagePayload): Promise<TaskItem | null> {
    return submit(() => createImageTask(payload))
  }

  function generateVideo(payload: CreateVideoPayload): Promise<TaskItem | null> {
    return submit(() => createVideoTask(payload))
  }

  function retry(id: number, confirmResubmit = false): Promise<TaskItem | null> {
    return submit(() => retryTask(id, confirmResubmit))
  }

  /** 轮询：只在有未完成任务时开启，全部结束自动停，避免空转 */
  function ensurePolling(): void {
    if (paused.value || timer || !pollEpisodeId || meta.value?.queue_enabled === false) return
    timer = setInterval(() => void tick(), 2000)
  }

  /** 登录过期时保留当前分集与任务，重新登录后立即加载进度。 */
  function setPollingPaused(value: boolean): void {
    if (paused.value === value) return
    paused.value = value
    if (paused.value) {
      revision++
      loading.value = false
      if (timer) clearInterval(timer)
      timer = null
    } else if (pollEpisodeId) {
      if (tasks.value.some(isActive)) ensurePolling()
      void load()
    }
  }

  async function tick(): Promise<void> {
    if (!tasks.value.some(isActive)) {
      if (timer) clearInterval(timer)
      timer = null
      return
    }
    if (paused.value || fetching || loading.value) return
    fetching = true
    const current = revision
    try {
      const fresh = await readTasks()
      if (revision === current) tasks.value = fresh
    } catch {
      // 轮询失败不打断用户操作，下一轮再试
    } finally {
      fetching = false
    }
  }

  async function startPolling(dramaId: number, episodeId: number): Promise<void> {
    stopPolling()
    pollDramaId = dramaId
    pollEpisodeId = episodeId
    tasks.value = []
    await Promise.all([loadMeta(), load()])
  }

  function stopPolling(): void {
    view++
    revision++
    error.value = ''
    meta.value = null
    pollDramaId = undefined
    pollEpisodeId = undefined
    loading.value = false
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  return {
    tasks,
    paused,
    meta,
    loading,
    error,
    activeCount,
    isActive,
    load,
    loadMeta,
    generateImage,
    generateVideo,
    retry,
    startPolling,
    stopPolling,
    setPollingPaused,
  }
})

/** 后端 detail 可能是字符串或数组，统一成可展示的一句话 */
function extractMessage(e: unknown): string {
  const raw = e as { response?: { data?: { detail?: unknown } }; message?: string }
  const detail = raw?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: string }
    if (first?.msg) return first.msg
  }
  return raw?.message ?? String(e)
}
