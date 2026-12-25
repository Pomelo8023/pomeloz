import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './assets/main.css'

// Tauri 环境下，页面是 tauri://localhost 协议，fetch('/api/...') 会打到 Tauri 自己
// 需要自动转发到本地后端 http://127.0.0.1:8765
const isTauri = '__TAURI_INTERNALS__' in window
if (isTauri) {
  const BACKEND = 'http://127.0.0.1:8765'
  const origFetch = window.fetch.bind(window)
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    if (typeof input === 'string' && input.startsWith('/api/')) {
      input = BACKEND + input
    }
    return origFetch(input, init)
  }
}

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.mount('#app')
