import { createRouter, createWebHistory } from 'vue-router'
import { session } from './stores/session'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    // No account/password screen: old /login links land on the course list.
    { path: '/login', redirect: '/courses' },
    { path: '/courses', name: 'courses', component: () => import('./views/CoursesView.vue'), meta: { auth: true } },
    { path: '/chat/:courseId/:conversationId?', name: 'chat',
      component: () => import('./views/ChatView.vue'), meta: { auth: true } },
    { path: '/', redirect: '/courses' },
    { path: '/:pathMatch(.*)*', redirect: '/courses' },
  ],
})

router.beforeEach(async () => {
  // session.load() silently opens the demo-student session when no cookie is
  // present, so every page is reachable without an account/password screen.
  await session.load()
  return true
})

export default router
