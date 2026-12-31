import type { ConversationSummary, ErrorEnvelope, MessageItem } from '../types'
import { ApiError, TOKEN_KEY, apiRequest, apiUrl } from './http'

export interface StreamChatBody {
  conversationId?: string | null
  clientMessageId: string
  message: string
}

export interface StreamChatCallbacks {
  onHeaders?: (headers: { conversationId?: string; messageId?: string; requestId?: string }) => void
  onEvent: (event: string, data: Record<string, unknown>) => void
}

const SSE_PATH = import.meta.env.VITE_SSE_PATH ?? '/api/chat/stream'

function parseBlock(block: string): { event: string; data: Record<string, unknown> } | null {
  let event = 'message'
  const dataLines: string[] = []
  for (const rawLine of block.split('\n')) {
    const line = rawLine.replace(/\r$/, '')
    if (!line || line.startsWith(':')) {
      continue
    }
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trim())
    }
  }
  if (dataLines.length === 0) {
    return null
  }
  try {
    return { event, data: JSON.parse(dataLines.join('\n')) as Record<string, unknown> }
  } catch {
    return null
  }
}

export async function fetchConversations(limit = 20, beforeId?: string | null): Promise<ConversationSummary[]> {
  const params = new URLSearchParams({ limit: String(limit) })
  if (beforeId) {
    params.set('beforeId', beforeId)
  }
  const data = await apiRequest<{ items?: ConversationSummary[] }>(`/api/conversations?${params.toString()}`)
  return Array.isArray(data?.items) ? data.items : []
}

export async function fetchConversationMessages(conversationId: string, limit = 100): Promise<MessageItem[]> {
  const data = await apiRequest<{ conversationId: string; items?: MessageItem[] }>(
    `/api/conversations/${encodeURIComponent(conversationId)}/messages?limit=${limit}`,
  )
  return Array.isArray(data?.items) ? data.items : []
}

export async function streamChat(body: StreamChatBody, callbacks: StreamChatCallbacks): Promise<void> {
  const token = localStorage.getItem(TOKEN_KEY)
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'Idempotency-Key': body.clientMessageId,
  }
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  let response: Response
  try {
    response = await fetch(apiUrl(SSE_PATH), {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
    })
  } catch {
    throw new ApiError('NETWORK_ERROR', '无法连接聊天服务，请稍后重试')
  }

  if (!response.ok) {
    const text = await response.text()
    let error: ErrorEnvelope = { code: `HTTP_${response.status}`, message: `请求失败（${response.status}）` }
    try {
      error = JSON.parse(text) as ErrorEnvelope
    } catch {
      // 保留默认错误
    }
    throw new ApiError(error.code, error.message, response.status, error.requestId)
  }

  callbacks.onHeaders?.({
    conversationId: response.headers.get('X-Conversation-Id') ?? undefined,
    messageId: response.headers.get('X-Message-Id') ?? undefined,
    requestId: response.headers.get('X-Request-Id') ?? undefined,
  })

  if (!response.body) {
    throw new ApiError('STREAM_UNAVAILABLE', '当前浏览器不支持流式响应')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''

  for (;;) {
    const { value, done } = await reader.read()
    if (done) {
      break
    }
    buffer += decoder.decode(value, { stream: true })
    let separator = buffer.indexOf('\n\n')
    while (separator >= 0) {
      const block = buffer.slice(0, separator)
      buffer = buffer.slice(separator + 2)
      const parsed = parseBlock(block)
      if (parsed) {
        callbacks.onEvent(parsed.event, parsed.data)
      }
      separator = buffer.indexOf('\n\n')
    }
  }

  buffer += decoder.decode()
  if (buffer.trim()) {
    const parsed = parseBlock(buffer)
    if (parsed) {
      callbacks.onEvent(parsed.event, parsed.data)
    }
  }
}
