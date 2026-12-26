<template>
  <div class="dl-page">
    <header class="dl-header">
      <button class="dl-back" aria-label="返回" @click="goBack">
        <PomeloIcon name="chevron-left" :size="20" />
      </button>
      <h1 class="dl-title">导出下载</h1>
      <div class="dl-header__spacer"></div>
    </header>

    <div class="dl-content">
      <p class="dl-tip">
        手机上直接下载到本机，不用再经过微信转发。下载后文件在手机的「下载」目录，
        iPhone 会弹分享面板，选「存储到文件」即可。
      </p>

      <div class="dl-cards">
        <section v-for="s in scopes" :key="s.key" class="dl-card">
          <div class="dl-card__head">
            <div class="dl-card__name">{{ s.label }}</div>
            <div class="dl-card__meta">
              <span v-if="stats[s.key]">{{ stats[s.key]?.files }} 个文件 · {{ (stats[s.key]?.lines || 0).toLocaleString() }} 行 · {{ stats[s.key]?.size }}</span>
              <span v-else-if="loading[s.key]" class="dl-loading">统计中…</span>
              <span v-else class="dl-error" @click="loadStats(s.key)">加载失败，点此重试</span>
            </div>
          </div>
          <div class="dl-card__actions">
            <button class="dl-btn dl-btn--ghost" :disabled="busy" @click="download(s.key, 'md')">
              <span v-if="busyKey === s.key + '-md'" class="dl-spin"></span>
              <template v-else>
                <PomeloIcon name="file" :size="15" />
                .md 文本
              </template>
            </button>
            <button class="dl-btn dl-btn--primary" :disabled="busy" @click="download(s.key, 'zip')">
              <span v-if="busyKey === s.key + '-zip'" class="dl-spin"></span>
              <template v-else>
                <PomeloIcon name="download" :size="15" />
                .zip 压缩包
              </template>
            </button>
          </div>
        </section>
      </div>

      <div class="dl-note">
        <strong>说明</strong>
        <ul>
          <li>.md 是把源码拼成一份文本，适合直接发给别的 AI 做审查；单份上限 12MB。</li>
          <li>.zip 是真实工程结构，适合备份或换机器继续开发。</li>
          <li>自动跳过 node_modules、.venv、dist、target、图片、数据库、密钥和 400KB 以上的大文件。</li>
          <li>只读打包，不会改动你的项目。</li>
        </ul>
      </div>

      <p v-if="lastMsg" class="dl-toast" :class="{ 'dl-toast--err': lastIsErr }">{{ lastMsg }}</p>
    </div>
  </div>
</template>

<script setup lang="ts">
import PomeloIcon from '@/components/PomeloIcon.vue'
import { errorMessage } from '@/utils/error'
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useSettingsStore } from '../stores/settings'
import { useProjectStore } from '../stores/project'

const router = useRouter()
const settingsStore = useSettingsStore()
const projectStore = useProjectStore()

function projectQuery(): string {
  const path = projectStore.currentProject?.path
  return path ? `&project_path=${encodeURIComponent(path)}` : ''
}

const scopes = [
  { key: 'frontend', label: '前端源码' },
  { key: 'backend', label: '后端源码' },
  { key: 'all', label: '完整工程' },
]

const stats = reactive<Record<string, { files: number; lines: number; size: string; project_name?: string } | null>>({})
const loading = reactive<Record<string, boolean>>({})
const busy = ref(false)
const busyKey = ref('')
const lastMsg = ref('')
const lastIsErr = ref(false)

async function loadStats(key: string) {
  loading[key] = true
  try {
    const r = await settingsStore.apiFetch(`/export/stats?scope=${key}${projectQuery()}`)
    if (!r.ok) throw new Error(String(r.status))
    stats[key] = await r.json()
  } catch {
    stats[key] = null
  } finally {
    loading[key] = false
  }
}

function notify(msg: string, isErr = false) {
  lastMsg.value = msg
  lastIsErr.value = isErr
  setTimeout(() => { lastMsg.value = '' }, 4000)
}

async function download(key: string, format: 'md' | 'zip') {
  if (busy.value) return
  busy.value = true
  busyKey.value = `${key}-${format}`
  try {
    const r = await settingsStore.apiFetch(`/export/download?scope=${key}&format=${format}${projectQuery()}`)
    if (!r.ok) {
      let detail = `HTTP ${r.status}`
      try { detail = (await r.json()).detail || detail } catch { /* ignore */ }
      throw new Error(detail)
    }
    const blob = await r.blob()
    const label = scopes.find(s => s.key === key)?.label || key
    const stamp = new Date().toISOString().slice(0, 16).replace(/[-:T]/g, '')
    const projName = stats[key]?.project_name || projectStore.currentProject?.name || 'PomeloZ'
    const filename = `${projName}-${label}-${stamp}.${format}`

    // 手机上用 blob + a[download]：Chrome 直接存进「下载」，
    // iOS Safari 会弹分享面板，可选「存储到文件」。
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 30000)

    const size = (blob.size / 1024 / 1024).toFixed(2)
    notify(`已开始下载 ${filename}（${size} MB）`)
  } catch (e) {
    notify(`下载失败：${errorMessage(e) || e}`, true)
  } finally {
    busy.value = false
    busyKey.value = ''
  }
}

function goBack() {
  if (window.history.length > 1) router.back()
  else router.push('/settings')
}

onMounted(async () => {
  // 导出当前项目，而不是写死的源码目录；等项目列表加载完再查统计
  try { await projectStore.loadProjects() } catch { /* 用本地缓存兜底 */ }
  scopes.forEach(s => loadStats(s.key))
})
</script>

<style scoped>
.dl-page {
  height: 100%;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
  background: transparent;
  color: var(--pomelo-text, #fff);
  display: flex;
  flex-direction: column;
  padding-bottom: env(safe-area-inset-bottom, 0px);
}
.dl-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 16px;
  position: sticky;
  top: 0;
  background: var(--pomelo-glass-bg);
  -webkit-backdrop-filter: blur(18px) saturate(160%);
  backdrop-filter: blur(18px) saturate(160%);
  z-index: 5;
}
.dl-back {
  width: 40px; height: 40px;
  display: flex; align-items: center; justify-content: center;
  background: var(--pomelo-glass-bg, #1c1c1e);
  border: 1px solid var(--pomelo-glass-border, transparent);
  color: var(--pomelo-text, #fff);
  border-radius: var(--pomelo-radius-full, 9999px);
  transition: var(--pomelo-transition, all .2s);
}
.dl-back:active { background: var(--pomelo-surface-highest, #2c2c2e); }
.dl-title { font-size: 22px; font-weight: 700; margin: 0; flex: 1; text-align: center; letter-spacing: .5px; }
.dl-header__spacer { width: 40px; }
.dl-content { padding: 4px 16px 24px; display: flex; flex-direction: column; gap: 14px; }
.dl-tip {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--pomelo-text-tertiary, #8e8e93);
  background: var(--pomelo-surface-high, #1c1c1e);
  border-radius: var(--pomelo-radius-md, 12px);
  padding: 11px 13px;
}
.dl-cards { display: flex; flex-direction: column; gap: 12px; }
.dl-card {
  border-radius: var(--pomelo-radius-lg, 16px);
  padding: 16px;
  background: var(--pomelo-glass-bg, #1c1c1e);
  border: 1px solid var(--pomelo-border, transparent);
  -webkit-backdrop-filter: blur(16px) saturate(150%);
  backdrop-filter: blur(16px) saturate(150%);
}
.dl-tip {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--pomelo-text-tertiary, #8e8e93);
  background: var(--pomelo-bg-soft, #1c1c1e);
  border: 1px solid var(--pomelo-border, transparent);
  border-radius: var(--pomelo-radius-md, 12px);
  padding: 11px 13px;
}
.dl-card__head { display: flex; flex-direction: column; gap: 5px; margin-bottom: 13px; }
.dl-card__name { font-size: 15.5px; font-weight: 600; }
.dl-card__meta { font-size: var(--pomelo-fs-xs); color: var(--pomelo-text-tertiary, #8e8e93); }
.dl-loading { opacity: .7; }
.dl-error { color: var(--pomelo-danger, #ff453a); text-decoration: underline; }
.dl-card__actions { display: flex; gap: 10px; }
.dl-btn {
  flex: 1;
  min-height: 44px;
  display: flex; align-items: center; justify-content: center; gap: 6px;
  border-radius: var(--pomelo-radius-md, 12px);
  font-size: 13.5px;
  font-weight: 500;
  border: 1px solid var(--pomelo-outline-variant, rgba(255,255,255,.12));
  background: transparent;
  color: inherit;
  transition: var(--pomelo-transition, all .2s);
}
.dl-btn--primary {
  background: var(--pomelo-grad-primary, var(--pomelo-primary, #f26b2a));
  border-color: transparent;
  color: var(--pomelo-on-primary, #fff);
  font-weight: 600;
  box-shadow: var(--pomelo-shadow-primary, 0 6px 20px color-mix(in srgb, var(--pomelo-primary) 32%, transparent));
}
.dl-btn:disabled { opacity: .45; }
.dl-btn:active:not(:disabled) { transform: scale(.97); }
.dl-spin {
  width: 14px; height: 14px; border-radius: 50%;
  border: 2px solid rgba(255, 255, 255, .3);
  border-top-color: currentColor;
  animation: dl-rotate .7s linear infinite;
}
@keyframes dl-rotate { to { transform: rotate(360deg); } }
.dl-note {
  font-size: var(--pomelo-fs-xs);
  line-height: 1.75;
  color: var(--pomelo-text-tertiary, #8e8e93);
  padding: 0 4px;
}
.dl-note strong { color: var(--pomelo-text-secondary, #ebebf5); font-weight: 500; }
.dl-note ul { margin: 6px 0 0; padding-left: 17px; }
.dl-note li { margin-bottom: 3px; }
.dl-toast {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  padding: 11px 13px;
  border-radius: var(--pomelo-radius-md, 12px);
  background: var(--pomelo-primary-container, color-mix(in srgb, var(--pomelo-primary) 15%, transparent));
  color: var(--pomelo-primary-light, #9dc45a);
  word-break: break-all;
}
.dl-toast--err { background: var(--pomelo-error-container, rgba(255,69,58,.15)); color: var(--pomelo-danger, #ff453a); }

@media (max-width: 768px) {
  .dl-content { padding: 4px 14px calc(24px + var(--pomeloz-inset-bottom, env(safe-area-inset-bottom, 0px))); }
}
</style>
