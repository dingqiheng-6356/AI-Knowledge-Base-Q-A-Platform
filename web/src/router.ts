import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'
import { session } from './stores/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('./views/LoginView.vue') },
    { path: '/courses', name: 'courses', component: () => import('./views/CoursesView.vue'), meta: { auth: true } },
    { path: '/chat/:courseId/:conversationId?', name: 'chat',
      component: () => import('./views/ChatView.vue'), meta: { auth: true } },
    { path: '/', redirect: '/courses' },
    { path: '/:pathMatch(.*)*', redirect: '/courses' },
  ],
})

router.beforeEach(async (to: RouteLocationNormalized) => {
  await session.load()
  if (to.meta.auth && !session.state.user) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.name === 'login' && session.state.user) {
    return { name: 'courses' }
  }
  return true
})

export default router
