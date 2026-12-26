// Retry state is a request-id, not a credential: it lets a failed question be
// retried with the SAME client_request_id after the page is refreshed.
// The backend takes over failed/stale turns for that id (chat.py _bootstrap).
const KEY = 'course-rag:retry:v1'

type Entry = { rid: string; question: string }
type Store = Record<string, Entry>

function read(): Store {
  try {
    return JSON.parse(sessionStorage.getItem(KEY) || '{}') as Store
  } catch {
    return {}
  }
}

function key(conversationId: number, question: string): string {
  return `${conversationId}::${question}`
}

export function remember(conversationId: number, question: string, rid: string): void {
  const store = read()
  store[key(conversationId, question)] = { rid, question }
  try { sessionStorage.setItem(KEY, JSON.stringify(store)) } catch { /* storage disabled */ }
}

export function lookup(conversationId: number, question: string): Entry | null {
  return read()[key(conversationId, question)] || null
}

export function forget(conversationId: number, question: string): void {
  const store = read()
  delete store[key(conversationId, question)]
  try { sessionStorage.setItem(KEY, JSON.stringify(store)) } catch { /* storage disabled */ }
}

export function newRequestId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return `web-${crypto.randomUUID()}`
  }
  return `web-${Date.now()}-${Math.random().toString(36).slice(2)}`
}
