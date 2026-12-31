import type { ApiEnvelope, ErrorEnvelope } from '../types'

// 默认走同源相对路径，由 Vite(dev) / Java(生产) 代理到后端，避免跨域与混合内容问题
const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

export const TOKEN_KEY = 'shopmind_token'
export const USER_KEY = 'shopmind_user'

export class ApiError extends Error {
  code: string
  status?: number
  requestId?: string

  constructor(code: string, message: string, status?: number, requestId?: string) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.requestId = requestId
  }
}

export function apiUrl(path: string): string {
  return `${BASE_URL}${path}`
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  headers.set('Content-Type', 'application/json')
  const token = localStorage.getItem(TOKEN_KEY)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  let response: Response
  try {
    response = await fetch(apiUrl(path), { ...options, headers })
  } catch {
    throw new ApiError('NETWORK_ERROR', '无法连接服务，请检查网络或服务是否启动')
  }

  const text = await response.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = null
    }
  }

  if (!response.ok) {
    const error = (body ?? {}) as ErrorEnvelope
    throw new ApiError(
      error.code ?? `HTTP_${response.status}`,
      error.message ?? `请求失败（${response.status}）`,
      response.status,
      error.requestId,
    )
  }

  const envelope = body as ApiEnvelope<T> | null
  if (envelope && typeof envelope === 'object' && 'code' in envelope && envelope.code !== 'OK') {
    throw new ApiError(envelope.code, envelope.message, response.status, envelope.requestId)
  }
  return (envelope as ApiEnvelope<T>).data
}
