import { defineConfig } from '@playwright/test'

// 浏览器端到端测试：跑在已启动的本机 PomeloZ 前端（默认 http://127.0.0.1:8765）
// WebSocket 由测试脚本拦截并回放事件，不消耗真实模型调用。
export default defineConfig({
  testDir: './e2e',
  testMatch: /.*\.e2e\.ts/,
  timeout: 60_000,
  // Mermaid 是约 5MB 的动态 chunk，并发太高时多个浏览器同时解析会把本机 CPU 打满，
  // 导致图表用例偶发超过 30s；限制到 2 workers 并放宽单条超时，避免误报。
  workers: 2,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: process.env.POMELOZ_E2E_URL || 'http://127.0.0.1:8765',
    headless: true,
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
    screenshot: 'only-on-failure',
  },
})