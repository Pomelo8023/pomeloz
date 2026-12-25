/// <reference types="vite/client" />

declare const __APP_VERSION__: string

declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent
  export default component
}


declare module 'echarts/lib/theme/dark.js' {
  const theme: Record<string, unknown>
  export default theme
}

