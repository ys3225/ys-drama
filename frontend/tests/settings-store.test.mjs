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
  value: { getItem: () => 'zh' }, configurable: true,
})
const { default: request } = await server.ssrLoadModule('/src/api/request.ts')
const { useSettingsStore } = await server.ssrLoadModule('/src/stores/settings.ts')

test('style presets support create, update, and delete through the settings store', async (t) => {
  const store = useSettingsStore(createPinia())
  const calls = []
  let styles = []
  const previous = request.defaults.adapter
  t.after(() => { request.defaults.adapter = previous })
  request.defaults.adapter = async (config) => {
    calls.push({ method: config.method, url: config.url, data: config.data })
    if (config.url === '/settings/styles' && config.method === 'post') {
      styles.push({ id: 42, ...JSON.parse(config.data) })
      return { status: 201, config, data: { code: 0, data: styles.at(-1) } }
    }
    if (config.url === '/settings/styles/42' && config.method === 'put') {
      styles = styles.map((style) => style.id === 42
        ? { ...style, ...JSON.parse(config.data) } : style)
      return { status: 200, config, data: { code: 0, data: styles[0] } }
    }
    if (config.url === '/settings/styles/42' && config.method === 'delete') {
      styles = styles.filter((style) => style.id !== 42)
      return { status: 200, config, data: { code: 0, data: { id: 42 } } }
    }
    if (config.url === '/settings/styles') {
      return { status: 200, config, data: { code: 0, data: styles } }
    }
    if (config.url === '/settings/configs') return { status: 200, config, data: { code: 0, data: [] } }
    if (config.url === '/settings/providers') return { status: 200, config, data: { code: 0, data: [] } }
    if (config.url === '/settings/bindings') return { status: 200, config, data: { code: 0, data: [] } }
    throw new Error(`Unexpected request ${config.method} ${config.url}`)
  }

  const created = {
    name: 'Noir', value: 'noir', prompt: 'High contrast monochrome.',
    description: 'QA preset', sort_order: 3, is_active: true,
  }
  await store.addStyle(created)
  assert.equal(store.styles[0].name, 'Noir')

  await store.editStyle(42, { name: 'Soft noir', is_active: false })
  assert.equal(store.styles[0].name, 'Soft noir')
  assert.equal(store.styles[0].is_active, false)

  await store.removeStyle(42)
  assert.deepEqual(store.styles, [])
  assert.deepEqual(calls.filter((call) => call.url.startsWith('/settings/styles'))
    .map((call) => [call.method, call.url]), [
    ['post', '/settings/styles'], ['get', '/settings/styles'],
    ['put', '/settings/styles/42'], ['get', '/settings/styles'],
    ['delete', '/settings/styles/42'], ['get', '/settings/styles'],
  ])
})
