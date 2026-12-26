<script setup lang="ts">
import { computed, ref, watch } from 'vue'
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

function openPdf(): void {
  if (!pdfUrl.value) return
  window.open(pdfUrl.value, '_blank', 'noopener')
  emit('opened-pdf', pdfUrl.value)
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
      </dl>

      <h3 class="source-section-title">原文片段</h3>
      <div class="snippet">{{ detail.snippet || '（无片段内容）' }}</div>

      <!-- PDF-only: TXT keeps its snippet but never shows a PDF button. -->
      <div v-if="detail.pdf_available && detail.pdf_page !== null" class="pdf-actions">
        <button class="btn btn-primary" type="button" @click="openPdf">
          在新标签打开 PDF 第 {{ detail.pdf_page }} 页
        </button>
        <p class="small muted">打开该引用自己版本的 PDF，并定位到物理页。</p>
      </div>
      <div v-else class="txt-note">此来源为 {{ detail.source_format.toUpperCase() }}，无 PDF 原文与物理页码；原文片段仍可核对，不显示 PDF 按钮。</div>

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
