<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, describeError, MAX_QUESTION_CHARS } from '../api/client'
import { forget, lookup, newRequestId, remember } from '../api/retry'
import type { ChatTurn, Conversation, ConversationDetail, SourceDetail } from '../api/types'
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
const groups = computed(() => {
  const recent: Conversation[] = []
  const older: Conversation[] = []
  for (const c of courseConversations.value) {
    (new Date(c.updated_at).toDateString() === today ? recent : older).push(c)
  }
  return [{ label: '今天', items: recent }, { label: '更早', items: older }]
    .filter((g) => g.items.length)
})

const draft = ref('')
const sending = ref(false)
const error = ref('')
const pageError = ref('')
const failed = ref<{ question: string; rid: string } | null>(null)
const pendingQuestion = ref('')
const startedAt = ref(0)
const tick = ref(Date.now())
let timer: number | undefined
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

async function scrollToBottom(): Promise<void> {
  await nextTick()
  if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}

async function loadConversations(): Promise<void> {
  const res = await api.conversations()
  conversations.value = res.conversations
}

async function loadDetail(): Promise<void> {
  if (activeId.value === null) { detail.value = null; return }
  detail.value = await api.conversation(activeId.value)
  await scrollToBottom()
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
  await scrollToBottom()
  try {
    await api.chat({ course_id: courseId.value, conversation_id: conversationId,
                     question, client_request_id: rid })
    forget(conversationId, question)
    await loadDetail()
    await loadConversations()
  } catch (err) {
    error.value = describeError(err)
    failed.value = { question, rid }           // same client_request_id on retry
    draft.value = question                     // failed question stays in the box
    try { await loadDetail() } catch { /* keep the local error banner */ }
  } finally {
    sending.value = false
    pendingQuestion.value = ''
    await scrollToBottom()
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
      <div class="conv-list">
        <template v-for="g in groups" :key="g.label">
          <div class="conv-group">{{ g.label }}</div>
          <button v-for="c in g.items" :key="c.id" class="conv-item"
                  :class="{ active: c.id === activeId }" :title="c.title"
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

      <div ref="scroller" class="messages-scroll">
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
            <div v-if="sending" class="turn">
              <div class="bubble user"><div class="user-text">{{ pendingQuestion }}</div></div>
              <div class="bubble assistant status-pending">
                <div class="assistant-avatar" aria-hidden="true">K</div>
                <div class="assistant-body">
                  <div class="assistant-meta"><span class="assistant-name">知识库助手</span>
                    <span class="status-pill pill-pending">生成中</span></div>
                  <div class="pending-note"><span class="pending-dots"><i /><i /><i /></span>
                    正在查阅课程资料并生成回答… 已等待 {{ elapsed }} 秒</div>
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
