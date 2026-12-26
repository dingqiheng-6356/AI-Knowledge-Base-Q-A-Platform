<script setup lang="ts">
import { useRouter } from 'vue-router'
import { api, describeError } from './api/client'
import { session } from './stores/session'
import { ref } from 'vue'

const router = useRouter()
const busy = ref(false)
const error = ref('')

async function logout(): Promise<void> {
  busy.value = true
  error.value = ''
  try {
    await api.logout()
    session.clear()
    await router.push({ name: 'login' })
  } catch (err) {
    error.value = describeError(err)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand" @click="router.push({ name: 'courses' })">
        <span class="brand-mark">K</span>
        <span>课程知识库问答</span>
        <span class="brand-sub">学生端</span>
      </div>
      <nav v-if="session.state.user" class="topnav">
        <router-link :to="{ name: 'courses' }">课程</router-link>
      </nav>
      <div class="topbar-right">
        <template v-if="session.state.user">
          <span class="user-chip">{{ session.state.user.display_name }}</span>
          <button class="btn btn-ghost" :disabled="busy" @click="logout">登出</button>
        </template>
        <span v-else class="user-chip muted">未登录</span>
      </div>
    </header>
    <div v-if="error" class="global-error">{{ error }}</div>
    <router-view />
  </div>
</template>
