<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, DEMO_USERNAME, describeError } from '../api/client'
import { session } from '../stores/session'

const route = useRoute()
const router = useRouter()
const username = ref(DEMO_USERNAME)
const password = ref('') // local, in-memory only: never logged or persisted
const busy = ref(false)
const error = ref('')

async function submit(): Promise<void> {
  if (busy.value) return
  error.value = ''
  if (!username.value.trim() || !password.value) {
    error.value = '请输入账号和密码'
    return
  }
  busy.value = true
  try {
    await api.login(username.value.trim(), password.value)
    password.value = ''
    session.set(await api.me())
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/courses'
    await router.push(redirect)
  } catch (err) {
    // Never echo the password, the response body or the cookie.
    error.value = err instanceof Error && 'status' in err && (err as { status: number }).status === 401
      ? '账号或密码不正确，请重试'
      : describeError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <section class="login-card">
      <div class="login-mark">K</div>
      <h1>课程知识库问答</h1>
      <p class="login-desc">登录后即可基于课程资料提问，回答中的引用可回溯到原文片段。</p>
      <p v-if="route.query.redirect" class="login-expired">会话已结束或已过期，请重新登录。</p>
      <form @submit.prevent="submit">
        <label class="field-label" for="username">学生账号</label>
        <input id="username" v-model="username" class="input" autocomplete="username" :disabled="busy" />
        <label class="field-label" for="password">密码</label>
        <input id="password" v-model="password" class="input" type="password"
               autocomplete="current-password" :disabled="busy" placeholder="请输入预置学生账号密码" />
        <div v-if="error" class="form-error" role="alert">{{ error }}</div>
        <button class="btn btn-primary login-submit" type="submit" :disabled="busy">
          {{ busy ? '登录中…' : '登录' }}
        </button>
      </form>
      <p class="login-note">仅在本地输入密码；前端不保存、不回显、不写入日志。</p>
    </section>
  </main>
</template>
