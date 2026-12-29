import type {
  ChatResult, Conversation, ConversationDetail, Course, CourseDocuments,
  SourceResponse, Student,
} from './types'

// The browser only ever talks to a same-origin prefix; Vite (dev) or nginx
// (container) proxies it to the real FastAPI service. Never hard-code a host.
export const API_BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')

export const MAX_QUESTION_CHARS = Number(import.meta.env.VITE_MAX_QUESTION_CHARS || 2000)
export const DEMO_USERNAME = import.meta.env.VITE_DEMO_USERNAME || 'gate2_demo'

type UnauthorizedHandler = () => void
let onUnauthorized: UnauthorizedHandler = () => {}
export function setUnauthorizedHandler(fn: UnauthorizedHandler): void {
  onUnauthorized = fn
}

export class ApiFailure extends Error {
  readonly status: number
  readonly code: string
  readonly serverMessage: string
  readonly retryable: boolean
  constructor(status: number, code: string, serverMessage: string, retryable: boolean) {
    super(`${status} ${code}`)
    this.status = status
    this.code = code
    this.serverMessage = serverMessage
    this.retryable = retryable
  }
}

const STATUS_TEXT: Record<number, string> = {
  400: '请求参数不正确，请修改后重试',
  401: '登录已过期，请重新登录',
  404: '未找到该资源，可能已被移除或不属于当前账号',
  409: '这一轮回答仍在处理中或发生冲突，请稍后重试',
  422: '请求格式不正确，请检查输入内容',
  500: '服务内部错误，请稍后重试',
  502: '生成/检索服务暂时不可用，可以重试',
  503: '服务依赖或配置暂不可用，请稍后重试',
}

export function describeError(err: unknown): string {
  if (err instanceof ApiFailure) {
    const base = STATUS_TEXT[err.status] || `请求失败（HTTP ${err.status}）`
    const extras: Record<string, string> = {
      QUESTION_TOO_LONG: '问题过长，请精简后再试',
      turn_in_progress: '上一轮还在生成，请稍后重试',
      LEASE_LOST: '本轮处理权已转移，请用同一请求重试',
    }
    const hint = extras[err.code]
    return `${hint || base}${err.code ? `（${err.code}）` : ''}`
  }
  if (err instanceof TypeError) return '无法连接服务，请检查后端与代理是否已启动'
  return '网络或未知错误，请稍后重试'
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      credentials: 'include', // HttpOnly cookie issued by /auth/login
      headers: { 'Content-Type': 'application/json' },
      ...init,
    })
  } catch (err) {
    throw new ApiFailure(0, 'NETWORK_ERROR', String(err), true)
  }
  let body: Record<string, unknown> = {}
  try {
    body = (await response.json()) as Record<string, unknown>
  } catch {
    // /file is a PDF, not JSON; callers that need bytes use sourceFileUrl().
  }
  if (!response.ok) {
    // /auth/me is an expected session probe: its 401 is handled by the router
    // guard, not by the global "any 401 expires the session" handler. This
    // avoids a fake "session expired" notice on a first-time /login visit.
    if (response.status === 401 && path !== '/auth/me' && path !== '/auth/demo-login') onUnauthorized()
    throw new ApiFailure(
      response.status,
      String(body.code || `HTTP_${response.status}`),
      String(body.message || ''),
      Boolean(body.retryable),
    )
  }
  return body as T
}

function post<T>(path: string, payload?: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: payload === undefined ? undefined : JSON.stringify(payload) })
}

export interface StreamEvent {
  event: 'meta' | 'stage' | 'delta' | 'final' | 'error'
  data: Record<string, unknown>
  metrics?: Record<string, number>
  http_equivalent?: number
}

/** Gate 6 A2: POST + fetch ReadableStream (EventSource cannot POST).
 *  NDJSON events arrive as real provider deltas; never a fake typing effect.
 */
export async function chatStream(payload: {
  course_id: number
  conversation_id: number
  question: string
  client_request_id: string
}, onEvent: (event: StreamEvent) => void): Promise<void> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}/chat/stream`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/x-ndjson' },
      body: JSON.stringify(payload),
    })
  } catch (err) {
    throw new ApiFailure(0, 'NETWORK_ERROR', String(err), true)
  }
  if (!response.ok) {
    let body: Record<string, unknown> = {}
    try { body = (await response.json()) as Record<string, unknown> } catch { /* non-JSON error */ }
    if (response.status === 401) onUnauthorized()
    throw new ApiFailure(response.status, String(body.code || `HTTP_${response.status}`),
                         String(body.message || ''), Boolean(body.retryable))
  }
  if (!response.body) throw new ApiFailure(0, 'NETWORK_ERROR', 'no readable stream', true)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  const consume = (line: string): void => {
    const text = line.trim()
    if (!text) return
    onEvent(JSON.parse(text) as StreamEvent)
  }
  try {
    while (true) {
      const { done, value } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      let cut: number
      while ((cut = buffer.indexOf('\n')) >= 0) {
        consume(buffer.slice(0, cut))
        buffer = buffer.slice(cut + 1)
      }
      if (done) break
    }
    consume(buffer)   // last line without a trailing newline
  } catch (err) {
    if (err instanceof ApiFailure) throw err
    throw new ApiFailure(0, 'NETWORK_ERROR', String(err), true)
  }
}

export const api = {
  // Password is only read from the login form in memory: never logged,
  // persisted, put in a URL or included in any evidence file.
  login: (username: string, password: string) =>
    post<{ ok: boolean; username: string; display_name: string }>('/auth/login', { username, password }),
  // No account/password UI: the server signs in the local demo student using
  // its own .env credentials and returns the same HttpOnly session cookie.
  demoLogin: () =>
    post<{ ok: boolean; username: string; display_name: string }>('/auth/demo-login'),
  logout: () => post<{ ok: boolean }>('/auth/logout'),
  me: () => request<Student>('/auth/me'),
  courses: () => request<{ courses: Course[] }>('/courses'),
  courseDocuments: (courseId: number) =>
    request<CourseDocuments>(`/courses/${courseId}/documents`),
  conversations: () => request<{ conversations: Conversation[] }>('/conversations'),
  createConversation: (courseId: number) =>
    post<{ ok: boolean; conversation_id: number; title: string; title_source: string }>(
      '/conversations', { course_id: courseId }),
  conversation: (id: number) => request<ConversationDetail>(`/conversations/${id}`),
  chat: (payload: {
    course_id: number
    conversation_id: number
    question: string
    client_request_id: string
  }) => post<ChatResult>('/chat', payload),
  source: (sourceId: number) => request<SourceResponse>(`/sources/${sourceId}`),
  feedback: (messageId: number, type: string) =>
    post<{ ok: boolean; message_id: number; type: string }>('/feedback', { message_id: messageId, type }),
}

export function sourceFileUrl(pdfUrl: string): string {
  return `${API_BASE}${pdfUrl}`
}
