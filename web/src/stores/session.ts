import { reactive, readonly } from 'vue'
import { api } from '../api/client'
import type { Student } from '../api/types'

const state = reactive({
  user: null as Student | null,
  ready: false,
})

let pending: Promise<void> | null = null

export const session = {
  state: readonly(state),
  async load(force = false): Promise<void> {
    if (state.ready && !force) return
    if (pending) return pending
    pending = (async () => {
      try {
        state.user = await api.me()
      } catch {
        // No login screen: open a demo-student session automatically once,
        // then read the profile. Credentials never reach the browser.
        try {
          await api.demoLogin()
          state.user = await api.me()
        } catch {
          state.user = null
        }
      } finally {
        state.ready = true
        pending = null
      }
    })()
    return pending
  },
  set(user: Student | null): void {
    state.user = user
    state.ready = true
  },
  clear(): void {
    state.user = null
    state.ready = true
  },
}
