<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { sourceFileUrl } from '../api/client'
import type { SourceDetail } from '../api/types'

const props = defineProps<{
  detail: SourceDetail | null
  loading: boolean
  error: string
  citationIndex: number | null
}>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'opened-pdf', url: string): void }>()

const pdfUrl = computed(() =>
  props.detail?.pdf_available && props.detail.pdf_url
    ? sourceFileUrl(props.detail.pdf_url) : '')
// PDF preview starts collapsed: the drawer stays compact, no forced height.
const previewOpen = ref(false)
watch(() => props.detail?.source_id, () => { previewOpen.value = false })

// Gate 6 A1: the anchor is a real span INSIDE the saved snippet. Only use the
// highlight when the offsets actually reproduce anchor_text in this snippet;
// otherwise show the complete snippet and the page-range hint (no fabrication).
//
// Backend offsets are PYTHON CODE-POINT indices (str[i]). JS String.slice uses
// UTF-16 code units, so a textbook chunk containing astral chars (e.g. the
// mathematical italic "𝑂"/"𝑛" in O(n²)) would misalign the highlight. Splitting
// into code points restores the exact same coordinate system as the DB offsets.
const snippetBox = ref<HTMLElement | null>(null)
const segments = computed(() => {
  const d = props.detail
  const chars = Array.from(d?.snippet || '')
  if (d?.anchor_status === 'matched' && d.anchor_text &&
      d.anchor_char_start !== null && d.anchor_char_end !== null &&
      chars.slice(d.anchor_char_start, d.anchor_char_end).join('') === d.anchor_text) {
    return { before: chars.slice(0, d.anchor_char_start).join(''), hit: d.anchor_text,
             after: chars.slice(d.anchor_char_end).join('') }
  }
  return { before: chars.join(''), hit: '', after: '' }
})

const pageJumps = computed(() => {
  const d = props.detail
  if (!d?.pdf_available || d.page_start === null || !d.pdf_url) return []
  const base = d.pdf_url.split('#')[0]
  const end = Math.min(d.page_end ?? d.page_start, d.page_start + 5)
  const pages: number[] = []
  for (let p = d.page_start; p <= end; p++) pages.push(p)
  return pages.map((p) => ({ page: p, url: sourceFileUrl(`${base}#page=${p}`),
                             active: p === d.pdf_page }))
})

// Scroll INSIDE the snippet box so the highlighted anchor is visible on open,
// while the rest of the chunk stays as readable context (never removed).
//
// hit.offsetTop is relative to offsetParent (.source-panel is position:fixed),
// NOT to the scrollable snippet, so using it overshoots by the whole drawer
// header/metadata height and scrolls the anchor OUT of view. Use viewport
// rects instead: the delta is already in the snippet's own scroll coordinates.
watch(() => [props.detail?.source_id, props.detail?.anchor_text], async () => {
  await nextTick()
  const box = snippetBox.value
  const hit = box?.querySelector('.anchor-hit') as HTMLElement | null
  if (box && hit) {
    const boxRect = box.getBoundingClientRect()
    const hitRect = hit.getBoundingClientRect()
    box.scrollTop += hitRect.top - boxRect.top - box.clientHeight / 3
  }
}, { flush: 'post' })

function openPdf(): void {
  if (!pdfUrl.value) return
  window.open(pdfUrl.value, '_blank', 'noopener')
  emit('opened-pdf', pdfUrl.value)
}
function openPage(url: string): void {
  window.open(url, '_blank', 'noopener')
  emit('opened-pdf', url)
}
</script>

<template>
  <aside class="source-panel" role="dialog" aria-label="来源核对">
    <div class="source-panel-head">
      <h2>来源核对<span v-if="citationIndex !== null" class="source-index">[{{ citationIndex }}]</span></h2>
      <button class="icon-btn" type="button" aria-label="关闭来源面板" @click="emit('close')">✕</button>
    </div>

    <div v-if="loading" class="empty-state">正在读取来源…</div>
    <div v-else-if="error" class="error-banner">{{ error }}</div>
    <template v-else-if="detail">
      <div v-if="!detail.source_available" class="source-warn">来源不可用，无法展示原文片段。</div>
      <dl class="source-meta">
        <dt>文件名</dt><dd>{{ detail.source_filename }}</dd>
        <dt>版本</dt><dd>v{{ detail.version_no }}</dd>
        <dt>页码</dt>
        <dd v-if="detail.page_start !== null">
          物理页 {{ detail.page_start }}<template v-if="detail.page_end !== null && detail.page_end !== detail.page_start">–{{ detail.page_end }}</template>
        </dd>
        <dd v-else class="muted">无物理页码（{{ detail.source_format.toUpperCase() }}）</dd>
        <dt>片段编号</dt><dd>chunk #{{ detail.chunk_id }}</dd>
        <dt v-if="detail.anchor_status === 'matched'">引用定位</dt>
        <dd v-if="detail.anchor_status === 'matched'" class="anchor-page">
          物理第 {{ detail.anchor_page }} 页（原文高亮）
        </dd>
      </dl>

      <h3 class="source-section-title">原文片段</h3>
      <p v-if="detail.page_hint" class="anchor-hint" data-role="anchor-page-hint">{{ detail.page_hint }}</p>
      <div ref="snippetBox" class="snippet" data-role="source-snippet"
      >{{ segments.before }}<mark v-if="segments.hit" class="anchor-hit" data-role="anchor-hit">{{ segments.hit }}</mark>{{ segments.after }}</div>

      <!-- PDF-only: TXT keeps its snippet but never shows a PDF button. -->
      <div v-if="detail.pdf_available && detail.pdf_page !== null" class="pdf-actions">
        <button class="btn btn-primary" type="button" @click="openPdf">
          在新标签打开 PDF 第 {{ detail.pdf_page }} 页
        </button>
        <p class="small muted">打开该引用自己版本的 PDF，并定位到引用锚点所在物理页。</p>
      </div>
      <div v-else class="txt-note">此来源为 {{ detail.source_format.toUpperCase() }}，无 PDF 原文与物理页码；原文片段仍可核对，不显示 PDF 按钮。</div>

      <div v-if="pageJumps.length > 1" class="page-jumps">
        <span class="small muted">跳转该片段覆盖的页码：</span>
        <button v-for="p in pageJumps" :key="p.page" type="button"
                class="page-jump" :class="{ active: p.active }"
                @click="openPage(p.url)">第 {{ p.page }} 页</button>
      </div>

      <div v-if="detail.pdf_available && detail.pdf_page !== null" class="preview-section">
        <button class="preview-toggle" type="button" @click="previewOpen = !previewOpen">
          {{ previewOpen ? '收起 PDF 预览 ▲' : '展开 PDF 预览 ▼' }}
        </button>
        <iframe v-if="previewOpen" class="pdf-preview" :src="pdfUrl"
                :title="`PDF 第 ${detail.pdf_page} 页预览`" />
      </div>

      <p class="source-limit"><span class="limit-tag">解析限制</span>{{ detail.parse_limitations }}</p>
    </template>
  </aside>
</template>
