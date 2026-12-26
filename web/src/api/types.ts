export interface Student {
  ok: boolean
  student_id: number
  username: string
  display_name: string
}

export interface Course {
  id: number
  code: string
  name: string
  description: string | null
}

export interface CourseDocument {
  name: string
  version_no: number
  source_filename: string
  version_id: number
}

export interface CourseDocuments {
  course: Course
  documents: CourseDocument[]
  parse_limitations: string
}

export interface Conversation {
  id: number
  course_id: number
  course_code: string
  course_name: string
  title: string
  title_source: string
  created_at: string
  updated_at: string
}

export interface SourceRef {
  id: number
  source_id: number
  chunk_id: number
  document_id: number
  version: number
  page_start: number | null
  page_end: number | null
  source_filename: string
}

export interface ChatMessage {
  id: number
  turn_id: number
  role: 'user' | 'assistant'
  content: string
  status: string
  created_at: string
  feedback_type: string | null
  sources: SourceRef[]
}

export interface ChatTurn {
  turn_id: number
  user?: ChatMessage
  assistant?: ChatMessage
}

export interface ConversationDetail {
  conversation: Conversation
  messages: ChatMessage[]
  turns: ChatTurn[]
}

export interface ChatResult {
  message_id: number
  conversation_id: number
  turn_id: number
  status: string
  answer: string
  sources: SourceRef[]
}

export interface SourceDetail {
  source_id: number
  message_id: number
  citation_index: number
  chunk_id: number
  document_version_id: number
  document_id: number
  version_no: number
  source_filename: string
  page_start: number | null
  page_end: number | null
  snippet: string | null
  source_available: boolean
  source_format: string
  pdf_available: boolean
  pdf_page: number | null
  pdf_url: string | null
  anchor_text: string | null
  anchor_page: number | null
  anchor_char_start: number | null
  anchor_char_end: number | null
  anchor_status: 'matched' | 'fallback' | null
  page_hint: string | null
  message: string
  parse_limitations: string
}

export interface SourceResponse {
  ok: boolean
  source: SourceDetail
}
