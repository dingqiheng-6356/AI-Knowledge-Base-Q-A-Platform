import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { setUnauthorizedHandler } from './api/client'
import { session } from './stores/session'
import './styles.css'

// Any 401 from any endpoint expires the local session and jumps to login.
setUnauthorizedHandler(() => {
  const current = router.currentRoute.value
  session.clear()
  // /auth/me on the login page itself returns 401 by design; no redirect loop
  // and no misleading "session expired" notice for a first-time visitor.
  if (current.name !== 'login') {
    void router.push({ name: 'login', query: { redirect: current.fullPath } })
  }
})

createApp(App).use(router).mount('#app')
