<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiFailure, api, chatStream, describeError, MAX_QUESTION_CHARS } from '../api/client'
import type { StreamEvent } from '../api/client'
import type { ChatResult, SourceRef } from '../api/types'
import { forget, lookup, newRequestId, remember } from '../api/retry'
import type { ChatTurn, Conversation, ConversationDetail, SourceDetail } from '../api/types'
import { groupConversations, topicOf } from '../utils/topics'
import AnswerText from '../components/AnswerText.vue'
import FeedbackBar from '../components/FeedbackBar.vue'
import SourcePanel from '../components/SourcePanel.vue'

const route = useRoute()
const router = useRouter()
const courseId = computed(() => Number(route.params.courseId))
const activeId = computed<number | null>(() =>
  route.params.conversationId ? Number(route.params.conversationId) : null)

const conversations = ref<Conversation[]>([])
const detail = ref<ConversationDetail | null>(null)
const courseConversations = computed(() =>
  conversations.value.filter((c) => c.course_id === courseId.value))
const turns = computed<ChatTurn[]>(() => detail.value?.turns ?? [])
const activeConversation = computed(() =>
  conversations.value.find((c) => c.id === activeId.value) || null)

const today = new Date().toDateString()
// Gate 6 A3: topic grouping by deterministic keywords, with a time-mode switch.
const groupMode = ref<'topic' | 'time'>('topic')
const groups = computed(() => groupConversations(courseConversations.value, groupMode.value, today))

const draft = ref('')
const sending = ref(false)
const error = ref('')
const pageError = ref('')
const failed = ref<{ question: string; rid: string } | null>(null)
const pendingQuestion = ref('')
const startedAt = ref(0)
const tick = ref(Date.now())
let timer: number | undefined
// Gate 6 A2: real stream state (deltas are throttled before re-rendering MD).
const streamText = ref('')
const streamSources = ref<SourceRef[]>([])
const streamStage = ref('')
const streamPhase = ref('')
const ttftMs = ref<number | null>(null)
const streamDeltas = ref(0)
const streamMetrics = ref<Record<string, number> | null>(null)
const userScrolledUp = ref(false)
let pendingDelta = ''
let flushTimer: number | undefined
const scroller = ref<HTMLElement | null>(null)
const composerInput = ref<HTMLTextAreaElement | null>(null)

const sidebarCollapsed = ref(false)
const sidebarMobileOpen = ref(false)
const isNarrow = ref(false)
let media: MediaQueryList | undefined
function syncNarrow(): void { isNarrow.value = media?.matches ?? false }
function toggleSidebar(): void {
  if (isNarrow.value) sidebarMobileOpen.value = !sidebarMobileOpen.value
  else sidebarCollapsed.value = !sidebarCollapsed.value
}
function closeMobile(): void { sidebarMobileOpen.value = false }

const panelOpen = ref(false)
const sourceDetail = ref<SourceDetail | null>(null)
const sourceLoading = ref(false)
const sourceError = ref('')
const citationIndex = ref<number | null>(null)
const feedbackBusyId = ref<number | null>(null)

const elapsed = computed(() => sending.value
  ? Math.max(0, Math.floor((tick.value - startedAt.value) / 1000)) : 0)
const tooLong = computed(() => draft.value.length > MAX_QUESTION_CHARS)
const trimmedEmpty = computed(() => !draft.value.trim() || tooLong.value || sending.value || !activeId.value)
const canSubmit = computed(() => !trimmedEmpty.value)

function formatTime(value: string): string {
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString('zh-CN', { hour12: false })
}

function statusLabel(status: string): string {
  return ({
    pending: '生成中', completed: '已回答', failed: '生成失败',
    insufficient_evidence: '资料不足', needs_clarification: '需要补充信息',
  } as Record<string, string>)[status] || status
}

function autoGrow(): void {
  const el = composerInput.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 160)}px`
}
watch(draft, () => void nextTick(autoGrow))

async function scrollToBottom(force = false): Promise<void> {
  await nextTick()
  if (scroller.value && (force || !userScrolledUp.value))
    scroller.value.scrollTop = scroller.value.scrollHeight
}

function onScroll(): void {
  const el = scroller.value
  if (!el) return
  userScrolledUp.value = el.scrollHeight - el.scrollTop - el.clientHeight > 120
}

function flushDelta(): void {
  if (!pendingDelta) return
  streamText.value += pendingDelta
  pendingDelta = ''
  void scrollToBottom()
}

async function loadConversations(): Promise<void> {
  const res = await api.conversations()
  conversations.value = res.conversations
}

async function loadDetail(): Promise<void> {
  if (activeId.value === null) { detail.value = null; return }
  detail.value = await api.conversation(activeId.value)
  await scrollToBottom(true)
}

async function refresh(): Promise<void> {
  pageError.value = ''
  try {
    await loadConversations()
    await loadDetail()
  } catch (err) {
    pageError.value = describeError(err)
  }
}

watch(() => [route.params.courseId, route.params.conversationId], () => {
  closeMobile()
  void refresh()
})
onMounted(() => {
  media = window.matchMedia('(max-width: 900px)')
  syncNarrow()
  media.addEventListener('change', syncNarrow)
  timer = window.setInterval(() => { tick.value = Date.now() }, 500)
  void refresh()
})
onUnmounted(() => {
  if (timer !== undefined) window.clearInterval(timer)
  media?.removeEventListener('change', syncNarrow)
})

async function newConversation(): Promise<void> {
  if (sending.value) return
  error.value = ''
  try {
    const res = await api.createConversation(courseId.value)
    await loadConversations()
    await router.push({ name: 'chat', params: { courseId: courseId.value, conversationId: res.conversation_id } })
  } catch (err) {
    error.value = describeError(err)
  }
}

function selectConversation(id: number): void {
  if (id === activeId.value || sending.value) return
  panelOpen.value = false
  closeMobile()
  void router.push({ name: 'chat', params: { courseId: courseId.value, conversationId: id } })
}

async function send(question: string, rid: string): Promise<void> {
  const conversationId = activeId.value
  if (!conversationId || sending.value) return
  sending.value = true
  error.value = ''
  draft.value = ''
  failed.value = null
  pendingQuestion.value = question
  startedAt.value = Date.now()
  // Gate 6 A2: reset real stream state for each turn.
  streamText.value = ''
  streamSources.value = []
  streamStage.value = '正在准备本轮问答…'
  streamPhase.value = 'pending'
  ttftMs.value = null
  streamDeltas.value = 0
  streamMetrics.value = null
  userScrolledUp.value = false
  pendingDelta = ''
  if (flushTimer !== undefined) { window.clearTimeout(flushTimer); flushTimer = undefined }
  await scrollToBottom(true)

  const outcome: { final: ChatResult | null; error: StreamEvent | null } =
    { final: null, error: null }
  const onEvent = (ev: StreamEvent): void => {
    if (ev.event === 'meta') {
      streamStage.value = '已创建本轮问答'
    } else if (ev.event === 'stage') {
      streamStage.value = ev.data.stage === 'retrieved'
        ? `已检索到 ${ev.data.candidates} 个片段，开始生成`
        : '正在逐段生成回答…'
    } else if (ev.event === 'delta') {
      pendingDelta += String(ev.data.text ?? '')
      streamDeltas.value += 1
      streamPhase.value = 'streaming'
      if (ttftMs.value === null) ttftMs.value = Date.now() - startedAt.value  // real TTFT
      if (flushTimer === undefined) {
        flushTimer = window.setTimeout(() => { flushTimer = undefined; flushDelta() }, 60)
      }
    } else if (ev.event === 'final') {
      outcome.final = ev.data as unknown as ChatResult
      streamMetrics.value = ev.metrics ?? null
      streamPhase.value = 'final'
    } else if (ev.event === 'error') {
      outcome.error = ev
    }
  }

  try {
    await chatStream({ course_id: courseId.value, conversation_id: conversationId,
                       question, client_request_id: rid }, onEvent)
    if (flushTimer !== undefined) { window.clearTimeout(flushTimer); flushTimer = undefined }
    flushDelta()
    if (outcome.error) {
      const ev = outcome.error
      throw new ApiFailure(Number(ev.http_equivalent || 502),
                           String(ev.data.code || 'STREAM_ERROR'),
                           String(ev.data.message || ''), Boolean(ev.data.retryable))
    }
    if (!outcome.final) throw new ApiFailure(0, 'NETWORK_ERROR', '流未收到 final 事件', true)
    // final: re-render with the CLEANED final text + real sources, so an
    // unclosed Markdown fence in the stream can never leave broken markup.
    streamText.value = outcome.final.answer
    streamSources.value = outcome.final.sources
    await nextTick()
    forget(conversationId, question)
    await loadDetail()
    await loadConversations()
  } catch (err) {
    error.value = describeError(err)
    failed.value = { question, rid }           // same client_request_id on retry
    draft.value = question                     // failed question stays in the box
    try { await loadDetail() } catch { /* keep the local error banner */ }
  } finally {
    if (flushTimer !== undefined) { window.clearTimeout(flushTimer); flushTimer = undefined }
    sending.value = false
    streamPhase.value = ''
    pendingQuestion.value = ''
    await scrollToBottom(true)
  }
}

function submit(): void {
  const question = draft.value.trim()
  if (!question || tooLong.value || sending.value || !activeId.value) return
  const rid = newRequestId()
  remember(activeId.value, question, rid)
  void send(question, rid)
}

function retry(): void {
  if (failed.value && !sending.value) void send(failed.value.question, failed.value.rid)
}

function retryTurn(turn: ChatTurn): void {
  const question = turn.user?.content || ''
  if (!question || !activeId.value || sending.value) return
  const saved = lookup(activeId.value, question)
  const rid = saved?.rid || newRequestId()
  remember(activeId.value, question, rid)
  void send(question, rid)
}

async function openSource(sourceId: number, index: number): Promise<void> {
  panelOpen.value = true
  sourceLoading.value = true
  sourceError.value = ''
  sourceDetail.value = null
  citationIndex.value = index
  try {
    const res = await api.source(sourceId)
    sourceDetail.value = res.source
  } catch (err) {
    sourceError.value = describeError(err)
  } finally {
    sourceLoading.value = false
  }
}

async function submitFeedback(messageId: number, type: string): Promise<void> {
  feedbackBusyId.value = messageId
  error.value = ''
  try {
    await api.feedback(messageId, type)
    await loadDetail() // read-back from GET /conversations/{id}, not local guesswork
  } catch (err) {
    error.value = describeError(err)
  } finally {
    feedbackBusyId.value = null
  }
}
</script>

<template>
  <div class="chat-layout" :class="{ 'sidebar-collapsed': sidebarCollapsed && !isNarrow,
                                    'sidebar-mobile-open': sidebarMobileOpen }">
    <aside class="conv-sidebar">
      <div class="sidebar-head">
        <div class="sidebar-brand">
          <span class="sidebar-title">对话</span>
          <button class="icon-btn sidebar-toggle" type="button" aria-label="收起历史栏"
                  @click="toggleSidebar">☰</button>
        </div>
        <button class="btn btn-primary new-conv" :disabled="sending" @click="newConversation">＋ 新建对话</button>
      </div>
      <p class="sidebar-course">{{ activeConversation?.course_code || courseConversations[0]?.course_code || courseId }}</p>
      <div class="group-mode">
        <button type="button" class="group-mode-btn" :class="{ active: groupMode === 'topic' }"
                data-mode="topic" @click="groupMode = 'topic'">按主题</button>
        <button type="button" class="group-mode-btn" :class="{ active: groupMode === 'time' }"
                data-mode="time" @click="groupMode = 'time'">按时间</button>
      </div>
      <div class="conv-list">
        <template v-for="g in groups" :key="g.label">
          <div class="conv-group" :data-topic-group="g.label">{{ g.label }}<span class="group-count">{{ g.items.length }}</span></div>
          <button v-for="c in g.items" :key="c.id" class="conv-item"
                  :class="{ active: c.id === activeId }" :title="c.title"
                  :data-topic="topicOf(c)"
                  @click="selectConversation(c.id)">
            <span class="conv-title">{{ c.title }}</span>
            <span class="conv-time">{{ formatTime(c.updated_at) }}</span>
          </button>
        </template>
        <p v-if="!courseConversations.length" class="muted small pad">还没有对话，点击「新建对话」开始。</p>
      </div>
      <div class="sidebar-foot">
        <router-link :to="{ name: 'courses' }" class="back-link">← 返回课程</router-link>
      </div>
    </aside>
    <div v-if="sidebarMobileOpen && isNarrow" class="sidebar-overlay" @click="closeMobile" />

    <section class="chat-main">
      <header class="chat-head">
        <button class="icon-btn sidebar-toggle" type="button" aria-label="展开或收起历史栏"
                @click="toggleSidebar">☰</button>
        <div class="chat-head-title">
          <h1>{{ activeConversation?.course_name || '课程问答' }}</h1>
          <p class="page-sub">{{ activeConversation?.title || '选择或新建一个对话' }} · 回答仅依据本课程已导入资料</p>
        </div>
        <div class="chat-head-actions">
          <button class="btn btn-ghost" :disabled="sending" @click="refresh">刷新</button>
        </div>
      </header>

      <div v-if="pageError" class="error-banner">{{ pageError }}</div>

      <div ref="scroller" class="messages-scroll" @scroll="onScroll">
        <div class="messages">
          <div v-if="!activeId" class="empty-state big">请先新建对话，再开始提问。</div>
          <template v-else>
            <div v-if="!turns.length && !sending" class="empty-state big">
              这是新对话。试着问：「中序遍历是什么？」
            </div>
            <div v-for="turn in turns" :key="turn.turn_id" class="turn">
              <div v-if="turn.user" class="bubble user">
                <div class="user-text">{{ turn.user.content }}</div>
              </div>
              <div v-if="turn.assistant" class="bubble assistant"
                   :class="`status-${turn.assistant.status}`">
                <div class="assistant-avatar" aria-hidden="true">K</div>
                <div class="assistant-body">
                  <div class="assistant-meta">
                    <span class="assistant-name">知识库助手</span>
                    <span class="status-pill" :class="`pill-${turn.assistant.status}`">
                      {{ statusLabel(turn.assistant.status) }}</span>
                  </div>
                  <div v-if="turn.assistant.status === 'pending'" class="pending-note">
                    <span class="pending-dots"><i /><i /><i /></span>正在查阅课程资料并生成回答…
                  </div>
                  <AnswerText v-else-if="turn.assistant.content" :text="turn.assistant.content"
                              :sources="turn.assistant.sources" @open="openSource" />
                  <div v-if="turn.assistant.status === 'insufficient_evidence'" class="status-hint">
                    当前课程资料不足以支持该问题，可换个说法或提问资料中的概念。
                  </div>
                  <div v-if="turn.assistant.status === 'failed'" class="status-hint error-hint">
                    这一轮生成失败，问题已保留在输入框；可用同一 client_request_id 重试。
                    <button class="btn btn-small" :disabled="sending" @click="retryTurn(turn)">重试该轮</button>
                  </div>
                  <FeedbackBar v-if="turn.assistant.content"
                               :value="turn.assistant.feedback_type"
                               :busy="feedbackBusyId === turn.assistant.id"
                               @submit="(t) => submitFeedback(turn.assistant!.id, t)" />
                </div>
              </div>
            </div>
            <div v-if="sending" class="turn" :data-stream-phase="streamPhase"
                 :data-stream-deltas="streamDeltas" :data-ttft-ms="ttftMs">
              <div class="bubble user"><div class="user-text">{{ pendingQuestion }}</div></div>
              <div class="bubble assistant status-pending">
                <div class="assistant-avatar" aria-hidden="true">K</div>
                <div class="assistant-body">
                  <div class="assistant-meta"><span class="assistant-name">知识库助手</span>
                    <span class="status-pill pill-pending">{{ streamPhase === 'final' ? '已完成' : '生成中' }}</span></div>
                  <!-- Real streamed Markdown: sources stay EMPTY until final so no
                       invalid [n] can ever become a clickable citation mid-stream. -->
                  <div v-if="streamText" class="stream-answer" data-role="stream-answer">
                    <AnswerText :text="streamText" :sources="streamSources" @open="openSource" />
                  </div>
                  <div class="pending-note" data-role="stream-stage">
                    <span class="pending-dots"><i /><i /><i /></span>
                    {{ streamStage }} · 已等待 {{ elapsed }} 秒<template v-if="ttftMs !== null"> · 首字 {{ ttftMs }} ms</template>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>

      <div class="composer-wrap">
        <div class="composer">
          <div v-if="error" class="error-banner composer-error">
            <span>{{ error }}</span>
            <button v-if="failed" class="btn btn-small" :disabled="sending" @click="retry">用同一请求重试</button>
          </div>
          <div class="composer-box">
            <textarea ref="composerInput" v-model="draft" class="composer-input" rows="1"
                      :disabled="!activeId || sending"
                      :placeholder="activeId ? '给课程资料提问…' : '请先新建对话'"
                      @input="autoGrow" @keydown.enter.exact.prevent="submit" />
            <button class="btn btn-primary send-btn" :disabled="!canSubmit" aria-label="发送"
                    @click="submit">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
                   stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M12 19V5" /><path d="m5 12 7-7 7 7" />
              </svg>
            </button>
          </div>
          <div class="composer-meta">
            <span :class="{ 'text-danger': tooLong }">
              {{ draft.length }} / {{ MAX_QUESTION_CHARS }} 字<template v-if="tooLong"> · 问题过长，请精简后再发送</template>
            </span>
            <span v-if="!draft.trim() && draft.length" class="muted">内容不能为空</span>
            <span v-if="sending" class="muted">提交中已禁用重复点击</span>
            <span>Enter 发送 · Shift+Enter 换行</span>
          </div>
        </div>
      </div>
    </section>

    <template v-if="panelOpen">
      <div class="source-overlay" @click="panelOpen = false" />
      <SourcePanel :detail="sourceDetail" :loading="sourceLoading"
                   :error="sourceError" :citation-index="citationIndex"
                   @close="panelOpen = false" />
    </template>
  </div>
</template>
