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

  const activeCount = computed(() => tasks.value.filter((t) => isActive(t)).length)

  function isActive(task: TaskItem): boolean {
    return ACTIVE.has(task.status ?? '')
  }

  async function load(dramaId?: number): Promise<void> {
    loading.value = true
    try {
      tasks.value = await getTasks({ drama_id: dramaId, limit: 50 })
      error.value = ''
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      loading.value = false
    }
  }

  async function loadMeta(): Promise<void> {
    try {
      meta.value = await getTaskMeta()
    } catch {
      meta.value = null
    }
  }

  async function generateImage(payload: CreateImagePayload): Promise<TaskItem | null> {
    error.value = ''
    try {
      const created = await createImageTask(payload)
      tasks.value = [created.task, ...tasks.value]
      ensurePolling()
      return created.task
    } catch (e) {
      error.value = extractMessage(e)
      return null
    }
  }

  async function generateVideo(payload: CreateVideoPayload): Promise<TaskItem | null> {
    error.value = ''
    try {
      const created = await createVideoTask(payload)
      tasks.value = [created.task, ...tasks.value]
      ensurePolling()
      return created.task
    } catch (e) {
      error.value = extractMessage(e)
      return null
    }
  }

  async function retry(id: number): Promise<TaskItem | null> {
    error.value = ''
    try {
      const created = await retryTask(id)
      replace(created.task)
      ensurePolling()
      return created.task
    } catch (e) {
      error.value = extractMessage(e)
      return null
    }
  }

  /** 轮询：只在有未完成任务时开启，全部结束自动停，避免空转 */
  function ensurePolling(): void {
    if (timer || !meta.value?.queue_enabled) return
    timer = setInterval(() => void tick(), 2000)
  }

  async function tick(): Promise<void> {
    if (!tasks.value.some(isActive)) {
      stopPolling()
      return
    }
    try {
      const fresh = await getTasks({ drama_id: pollDramaId, limit: 50 })
      tasks.value = fresh
    } catch {
      // 轮询失败不打断用户操作，下一轮再试
    }
  }

  function startPolling(dramaId?: number): void {
    pollDramaId = dramaId
    ensurePolling()
  }

  function stopPolling(): void {
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  function replace(task: TaskItem): void {
    tasks.value = tasks.value.map((t) => (t.id === task.id ? task : t))
  }

  return {
    tasks,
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
