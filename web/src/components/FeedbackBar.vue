<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ value: string | null; busy?: boolean }>()
const emit = defineEmits<{ (e: 'submit', type: string): void }>()

const options = [
  { type: 'helpful', label: '有帮助', icon: '👍' },
  { type: 'unresolved', label: '未解决', icon: '○' },
  { type: 'citation_inaccurate', label: '引用不准确', icon: '⚑' },
]
const savedLabel = computed(() =>
  options.find((o) => o.type === props.value)?.label || '')
</script>

<template>
  <div class="feedback-bar">
    <span class="feedback-label">这条回答</span>
    <button v-for="o in options" :key="o.type" type="button" class="feedback-btn"
            :class="{ selected: props.value === o.type }" :disabled="props.busy"
            :aria-pressed="props.value === o.type"
            @click="emit('submit', o.type)">
      <span class="fb-icon" aria-hidden="true">{{ o.icon }}</span>{{ o.label }}
    </button>
    <span v-if="props.value" class="feedback-saved">✓ 已记录：你的反馈「{{ savedLabel }}」</span>
  </div>
</template>
