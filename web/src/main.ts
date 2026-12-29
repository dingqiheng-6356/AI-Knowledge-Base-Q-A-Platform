import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { setUnauthorizedHandler } from './api/client'
import { session } from './stores/session'
import './styles.css'

// Any 401 expires the local session; silently re-establish the demo session
// instead of jumping to a login screen (there is no account/password page).
let reloggingIn = false
setUnauthorizedHandler(() => {
  session.clear()
  if (reloggingIn) return
  reloggingIn = true
  void session.load(true).finally(() => { reloggingIn = false })
})

createApp(App).use(router).mount('#app')
