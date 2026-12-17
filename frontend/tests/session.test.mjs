import assert from 'node:assert/strict'
import { after, test } from 'node:test'
import { createPinia } from 'pinia'
import { createServer } from 'vite'

const server = await createServer({
  appType: 'custom',
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
after(() => server.close())
Object.defineProperty(globalThis, 'localStorage', {
  value: { getItem: () => 'zh' },
  configurable: true,
})
const { default: request } = await server.ssrLoadModule('/src/api/request.ts')
const { useTaskStore } = await server.ssrLoadModule('/src/stores/task.ts')
const { useDramaStore } = await server.ssrLoadModule('/src/stores/drama.ts')

function mockRequests(t, respond) {
  const previous = request.defaults.adapter
  t.after(() => { request.defaults.adapter = previous })
  request.defaults.adapter = async (config) => ({
    status: 200, config, data: { code: 0, data: await respond(config) },
  })
}

test('切换同一剧集的分集后，旧的生成和重试响应不会打断新集加载', async (t) => {
  const store = useTaskStore(createPinia())
  t.after(() => store.stopPolling())
  let finishOld, finishNew
  const oldResponse = new Promise(resolve => { finishOld = resolve })
  const newResponse = new Promise(resolve => { finishNew = resolve })
  mockRequests(t, ({ url, params }) => {
    if (url === '/tasks/meta') return { queue_enabled: true }
    if (url === '/tasks') return params.episode_id === 1 ? [] : newResponse
    return oldResponse
  })
  await store.startPolling(7, 1)
  const pending = [
    store.generateVideo({ storyboard_id: 1, prompt: '清晨' }),
    store.generateImage({ storyboard_id: 2, prompt: '雨夜' }),
    store.retry(3),
  ]
  const next = store.startPolling(7, 2)
  finishOld({ task: { id: 3, drama_id: 7, status: 'processing' } })
  await Promise.all(pending)
  assert.deepEqual(store.tasks, [])
  assert.equal(store.loading, true)
  finishNew([{ id: 9, drama_id: 7, status: 'completed' }])
  await next
  assert.deepEqual(store.tasks.map(task => task.id), [9])
  assert.equal(store.loading, false)
})

test('同一分集并行生成的任务乱序返回后仍全部可见', async (t) => {
  const store = useTaskStore(createPinia())
  t.after(() => store.stopPolling())
  let release
  const slow = new Promise(resolve => { release = resolve })
  mockRequests(t, async ({ url, data }) => {
    if (url === '/tasks/meta') return { queue_enabled: true }
    if (url === '/tasks') return []
    const { storyboard_id: id } = JSON.parse(data)
    if (id === 1) await slow
    return { task: { id, drama_id: 7, status: 'processing' } }
  })
  await store.startPolling(7, 1)
  const first = store.generateVideo({ storyboard_id: 1, prompt: '晨雾' })
  await store.generateVideo({ storyboard_id: 2, prompt: '雨后' })
  assert.deepEqual(store.tasks.map(task => task.id), [2])
  release()
  await first
  assert.deepEqual(store.tasks.map(task => task.id).sort(), [1, 2])
  assert.equal(store.activeCount, 2)
})

test('迟到的旧分集和剧集请求不会覆盖新页面的模型、标题及列表', async (t) => {
  const drama = useDramaStore(createPinia())
  let release
  const pending = new Promise(resolve => { release = resolve })
  mockRequests(t, async ({ url, params }) => {
    const id = params?.drama_id ?? Number(url.split('/').pop())
    if (id === 1) await pending
    return url === '/episodes' ? { items: [{ id }] } : { id, video_config_id: id + 5 }
  })
  const load = id => Promise.all([drama.getDrama(id), drama.loadEpisodes(id), drama.getEpisode(id)])
  const old = load(1)
  await load(2)
  release()
  await old
  assert.equal(drama.currentEpisode.video_config_id, 7)
  assert.equal(drama.currentDrama.id, 2)
  assert.equal(drama.episodes[0].id, 2)
})

test('会话过期后暂停任务查询，重新登录后读取同一分集最新状态', async (t) => {
  const store = useTaskStore(createPinia())
  const sent = []
  let tick
  let expired = 0
  globalThis.window = new EventTarget()
  window.addEventListener('studio-expired', () => {
    expired++
    store.setPollingPaused(true)
  })
  t.mock.method(globalThis, 'setInterval', (fn) => { tick = fn; return 1 })
  t.mock.method(globalThis, 'clearInterval', () => { tick = undefined })
  const previous = request.defaults.adapter
  t.after(() => {
    store.stopPolling()
    request.defaults.adapter = previous
    delete globalThis.window
  })
  request.defaults.adapter = async (config) => {
    let data = { queue_enabled: true }
    if (config.url === '/tasks') {
      sent.push(config.params.episode_id)
      if (sent.length === 2) throw { response: { status: 401 }, config }
      data = [{ id: 8, status: sent.length === 1 ? 'processing' : 'completed' }]
    }
    return { status: 200, data: { code: 0, data }, config }
  }
  await store.startPolling(1, 12)
  assert.equal(store.activeCount, 1)
  const queued = tick
  tick()
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(tick, undefined)
  queued()
  await store.load()
  assert.deepEqual(sent, [12, 12])
  assert.equal(expired, 1)
  assert.equal(store.activeCount, 1)
  store.setPollingPaused(false)
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(sent, [12, 12, 12])
  assert.equal(store.tasks[0].status, 'completed')
  tick()
  assert.equal(tick, undefined)

  store.setPollingPaused(true)
  store.stopPolling()
  store.setPollingPaused(false)
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(sent, [12, 12, 12])
})
