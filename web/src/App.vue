<script setup lang="ts">
import { useRouter } from 'vue-router'
import { session } from './stores/session'

const router = useRouter()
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
        <span v-if="session.state.user" class="user-chip">{{ session.state.user.display_name }}</span>
        <span v-else-if="!session.state.ready" class="user-chip muted">连接中…</span>
        <span v-else class="user-chip muted">演示会话未建立</span>
      </div>
    </header>
    <div v-if="session.state.ready && !session.state.user" class="global-error" role="alert">
      无法建立演示会话，请确认后端服务已启动并已配置演示账号。
    </div>
    <router-view />
  </div>
</template>
