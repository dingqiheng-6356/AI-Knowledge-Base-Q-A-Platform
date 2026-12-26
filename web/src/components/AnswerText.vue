<script setup lang="ts">
import { computed } from 'vue'
import type { SourceRef } from '../api/types'
import { renderAnswer } from '../utils/markdown'

const props = defineProps<{ text: string; sources: SourceRef[] }>()
const emit = defineEmits<{ (e: 'open', sourceId: number, index: number): void }>()

// v-html receives ONLY the sanitized + enhanced HTML from renderAnswer().
const html = computed(() => renderAnswer(props.text, props.sources))

function onClick(event: MouseEvent): void {
  const target = event.target as HTMLElement | null
  const cite = target?.closest?.('.cite-link') as HTMLElement | null
  if (cite?.dataset.sourceId) {
    emit('open', Number(cite.dataset.sourceId), Number(cite.dataset.citeIndex))
    return
  }
  const copy = target?.closest?.('.copy-code') as HTMLButtonElement | null
  if (copy) {
    const code = copy.closest('.code-block')?.querySelector('pre')?.textContent || ''
    void navigator.clipboard?.writeText(code).catch(() => {})
    copy.textContent = '已复制'
    window.setTimeout(() => { copy.textContent = '复制' }, 1600)
  }
}
</script>

<template>
  <!-- [n] stays clickable AFTER Markdown rendering; code spans are excluded. -->
  <div class="answer-text" v-html="html" @click="onClick" />
</template>
