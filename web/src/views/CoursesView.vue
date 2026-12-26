<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, describeError } from '../api/client'
import type { Course, CourseDocuments } from '../api/types'

const router = useRouter()
const courses = ref<Course[]>([])
const details = ref<Record<number, CourseDocuments>>({})
const loading = ref(true)
const error = ref('')

async function load(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const res = await api.courses()
    courses.value = res.courses
    // Real /courses/{id}/documents for every accessible course: file list +
    // parse limitations are shown on the course page itself.
    const entries = await Promise.all(res.courses.map(async (c) => {
      const d = await api.courseDocuments(c.id)
      return [c.id, d] as const
    }))
    details.value = Object.fromEntries(entries)
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

onMounted(load)

function enter(courseId: number): void {
  void router.push({ name: 'chat', params: { courseId } })
}
</script>

<template>
  <main class="page-container">
    <div class="page-head">
      <div>
        <h1>我的课程</h1>
        <p class="page-sub">选择课程进入问答；资料清单与解析限制来自真实接口。</p>
      </div>
      <button class="btn btn-ghost" :disabled="loading" @click="load">刷新</button>
    </div>
    <div v-if="error" class="error-banner">{{ error }}</div>
    <div v-if="loading" class="empty-state">正在加载课程…</div>
    <div v-else-if="!courses.length" class="empty-state">当前没有可访问的课程。</div>
    <div v-else class="course-grid">
      <article v-for="c in courses" :key="c.id" class="course-card" role="button"
               tabindex="0" @click="enter(c.id)" @keydown.enter="enter(c.id)">
        <div class="course-card-head">
          <span class="course-code">{{ c.code }}</span>
          <h2>{{ c.name }}</h2>
        </div>
        <p class="course-desc">{{ c.description || '课程资料问答' }}</p>
        <div class="course-section">
          <h3>资料清单 <span class="count">{{ details[c.id]?.documents.length ?? 0 }}</span></h3>
          <ul v-if="details[c.id]?.documents.length" class="doc-list">
            <li v-for="d in details[c.id]!.documents" :key="d.version_id">
              <span class="doc-name">{{ d.source_filename }}</span>
              <span class="doc-version">v{{ d.version_no }}</span>
            </li>
          </ul>
          <p v-else class="muted small">暂无已就绪资料</p>
        </div>
        <details class="limit-details" open>
          <summary>解析限制说明</summary>
          <p class="limitations"><span class="limit-tag">解析限制</span>
            {{ details[c.id]?.parse_limitations || '加载中…' }}</p>
        </details>
        <div class="course-enter">进入问答 <span>→</span></div>
      </article>
    </div>
  </main>
</template>
