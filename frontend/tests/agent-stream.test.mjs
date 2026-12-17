// 在 frontend 目录执行 node --test tests/agent-stream.test.mjs，无需真实模型或浏览器。
import assert from 'node:assert/strict'
import { after, test } from 'node:test'
import { createPinia } from 'pinia'
import { createServer } from 'vite'

const server = await createServer({
  appType: 'custom',
  server: { middlewareMode: true, hmr: false, watch: null },
  optimizeDeps: { noDiscovery: true },
})
after(() => server.close())
Object.defineProperty(globalThis, 'localStorage', {
  value: { getItem: (name) => name === 'locale' ? 'zh' : null },
  configurable: true,
})
const { streamSse } = await server.ssrLoadModule('/src/composables/useSse.ts')
const { useAgentStore } = await server.ssrLoadModule('/src/stores/agent.ts')

test('保留中文、空行与缩进，正确处理跨块 UTF-8、CRLF 和心跳', async (t) => {
  const packet = ': ping\r\n\r\nevent: token\r\ndata:  甲 \r\ndata: \r\ndata: 乙\r\n\r\nevent: done\ndata: \n\n'
  t.mock.method(globalThis, 'fetch', async () =>
    new Response(new ReadableStream({
      start(controller) {
        for (const value of new TextEncoder().encode(packet)) controller.enqueue(Uint8Array.of(value))
        controller.close()
      },
    })),
  )
  const events = []
  await streamSse('/local', {}, { onEvent: (name, data) => events.push([name, data]) })
  assert.deepEqual(events, [['token', ' 甲 \n\n乙'], ['done', '']])
})

test('HTTP 失败、SSE 错误和断流均不会提示成功', async (t) => {
  const agent = useAgentStore(createPinia())
  const responses = [
    new Response(null, { status: 500 }),
    new Response('event: error\ndata: 配置已停用\n\n'),
    new Response('event: token\ndata: 半句\n\n'),
  ]
  t.mock.method(globalThis, 'fetch', async () => responses.shift())
  while (responses.length > 0) {
    assert.equal(await agent.runRewrite(1), false)
    assert.ok(agent.error)
    assert.equal(agent.running, false)
    assert.deepEqual(agent.statusLog, [])
  }
})

test('切换分集或取消后到达的旧事件不得污染当前分集', async (t) => {
  const agent = useAgentStore(createPinia())
  const replies = []
  t.mock.method(globalThis, 'fetch', () => new Promise((resolve) => replies.push(resolve)))
  const oldRequest = agent.runRewrite(1)
  const nextRequest = agent.runExtract(2)
  replies[0](new Response('event: token\ndata: 旧结果\n\nevent: done\ndata: ok\n\n'))
  assert.equal(await oldRequest, false)
  assert.equal(agent.activeEpisodeId, 2)
  assert.equal(agent.running, true)
  assert.equal(agent.streamText, '')
  agent.cancel()
  replies[1](new Response('event: error\ndata: 旧错误\n\n'))
  assert.equal(await nextRequest, false)
  assert.equal(agent.running, false)
  assert.equal(agent.error, '')
})
