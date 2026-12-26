import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

// Gate 3: same-origin dev proxy. The browser only talks to /api on the Vite
// origin; Vite forwards to the real FastAPI backend (no CORS, HttpOnly cookie
// stays on one origin). Both API base and proxy target are configurable.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target = env.VITE_PROXY_TARGET || 'http://127.0.0.1:8000'
  return {
    plugins: [vue()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target,
          changeOrigin: true,
          rewrite: (path: string) => path.replace(/^\/api/, ''),
        },
      },
    },
    preview: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target,
          changeOrigin: true,
          rewrite: (path: string) => path.replace(/^\/api/, ''),
        },
      },
    },
    build: { outDir: 'dist', emptyOutDir: true },
  }
})
