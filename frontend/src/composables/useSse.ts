/**
 * SSE 流式连接封装。
 *
 * 通过同源 POST 提交参数，浏览器自动携带工作室会话。
 */
import { i18n } from '@/locales'

export interface SseHandlers {
  onEvent: (event: string, data: string) => void
  onError?: (error: Error) => void
  signal?: AbortSignal
}

export async function streamSse(url: string, body: unknown, handlers: SseHandlers): Promise<void> {
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(body),
    signal: handlers.signal,
  })

  if (!response.ok || !response.body) {
    if (response.status === 401) window.dispatchEvent(new Event('studio-expired'))
    const body = await response.json().catch(() => null)
    const message = typeof body?.detail === 'string'
      ? body.detail
      : i18n.global.t('errors.sseFailed', { status: response.status })
    const error = new Error(message)
    handlers.onError?.(error)
    throw error
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      // 保留半个 UTF-8 字符、跨块的 CRLF 及正文两端的空格。
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        let event = 'message'
        const dataLines: string[] = []
        for (const line of block.split(/\r?\n/)) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''))
        }
        if (!dataLines.length) continue
        const data = dataLines.join('\n')
        handlers.onEvent(event, data)
        if (event === 'error') throw new Error(data || i18n.global.t('common.failed'))
        if (event === 'done') return
      }
    }
    // 未收到 done 的 EOF 可能来自断线或代理故障，不能标为保存成功。
    throw new Error(i18n.global.t('errors.networkError'))
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
