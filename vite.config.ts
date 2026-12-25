import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'
import { existsSync, rmSync, statSync, readFileSync } from 'fs'

const APP_VERSION = JSON.parse(readFileSync(resolve(__dirname, 'package.json'), 'utf-8')).version

// public/ 里放着一个 6.2MB 的 ChillRoundM.ttf，但 @font-face 只引用 woff2（2.2MB）。
// Vite 会把 public/ 原样拷进产物，所以构建完再把没被引用的那份删掉，源文件不动。
const UNUSED_PUBLIC_ASSETS = ['fonts/ChillRoundM.ttf']

function dropUnusedPublicAssets() {
  let outDir = 'dist'
  return {
    name: 'drop-unused-public-assets',
    apply: 'build' as const,
    configResolved(config: any) {
      outDir = config.build.outDir || 'dist'
    },
    closeBundle() {
      for (const rel of UNUSED_PUBLIC_ASSETS) {
        const file = resolve(__dirname, outDir, rel)
        if (!existsSync(file)) continue
        const kb = Math.round(statSync(file).size / 1024)
        rmSync(file, { force: true })
        console.log(`[drop-unused] 移除未被引用的静态资源 ${rel}（省 ${kb} KB）`)
      }
    },
  }
}

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(APP_VERSION) },
  plugins: [
    vue(),
    dropUnusedPublicAssets(),
    {
      name: 'remove-crossorigin',
      transformIndexHtml(html) {
        return html.replace(/ crossorigin/g, '')
      }
    }
  ],
  clearScreen: false,
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 1420,
    strictPort: true,
    host: true,
  },
  envPrefix: ['VITE_', 'TAURI_'],
  build: {
    target: 'es2021',
    minify: 'esbuild',
    // 关掉 modulepreload：默认会把 mermaid(5.1MB)/katex/highlight 这些
    // 低频大块在首屏 index.html 里预加载，手机第一次打开要多下 5MB+。
    // 这些库本来就在用到时才 await import()，不需要预热。
    modulePreload: false,
    sourcemap: false,  // 生产包带 sourcemap 会把源码（含接口路径、本地存储键名）一起发出去
    rollupOptions: {
      output: {
        // 拆包：图表/流程图/公式体积大且低频，单独成块，首屏只加载主包
        manualChunks(id) {
          if (!id.includes('node_modules') && !id.includes('echartsLazy')) return
          // mermaid 原生按 diagram 类型动态 import 分包：不再强塞进同一个 chunk，
          // 让 flowchart 只下载核心 + 流程图代码，其它图种用到时才按需下载。
          if (id.includes('echarts') || id.includes('zrender') || id.includes('echartsLazy')) return 'echarts'
          if (id.includes('katex')) return 'katex'
          if (id.includes('highlight.js')) return 'highlight'
          if (id.includes('marked') || id.includes('dompurify')) return 'markdown'
        },
      },
    },
  },
})
