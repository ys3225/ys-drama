/**
 * SSE 流式连接封装。
 *
 * 必须用 fetch + ReadableStream 手动解析，不能用 EventSource：
 * EventSource 只支持 GET 且无法携带 Authorization header，JWT 鉴权下必然 401。
 */
import { i18n } from '@/locales'

export interface SseHandlers {
  onEvent: (event: string, data: string) => void
  onError?: (error: Error) => void
  signal?: AbortSignal
}

export async function streamSse(url: string, body: unknown, handlers: SseHandlers): Promise<void> {
  const token = localStorage.getItem('token')
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
    signal: handlers.signal,
  })

  if (!response.ok || !response.body) {
    handlers.onError?.(
      new Error(i18n.global.t('errors.sseFailed', { status: response.status })),
    )
    return
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })

    // SSE 以空行分隔事件
    const blocks = buffer.split('\n\n')
    buffer = blocks.pop() ?? ''
    for (const block of blocks) {
      let event = 'message'
      const dataLines: string[] = []
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
      }
      if (dataLines.length) handlers.onEvent(event, dataLines.join('\n'))
    }
  }
}
