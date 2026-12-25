<template>
  <div class="pomeloz-app" :class="theme">
    <!-- 没配对就先别进主界面，否则每条请求都是 401，用户只会看到"连不上" -->
    <div v-if="needsPairing" class="pairing">
      <div class="pairing__card">
        <div class="pairing__logo">P</div>
        <h1 class="pairing__title">和电脑连一下</h1>
        <p class="pairing__desc">
          在电脑上打开 PomeloZ，进入<b>设置 → 连接手机</b>，把这 6 位配对码输进来。
          <br />配一次就记住了，以后打开直接进。
        </p>
        <input
          v-model="pairCodeInput"
          class="pairing__input"
          type="text"
          inputmode="numeric"
          maxlength="6"
          placeholder="000000"
          @keyup.enter="submitPairCode"
        />
        <p v-if="pairError" class="pairing__err">{{ pairError }}</p>
        <button class="pairing__btn" :disabled="pairBusy" @click="submitPairCode">
          {{ pairBusy ? '配对中…' : '连接电脑' }}
        </button>
        <p class="pairing__hint">
          也可以在电脑上用手机相机扫码，扫完这页会自动进入。
        </p>
      </div>
    </div>
    <template v-else>
      <router-view />

      <!-- 首次启动选一次安全档位。不放关闭按钮：不选就没有安全的默认值，
           让他滑过去等于默认拿"宽松"档去动文件。 -->
      <div v-if="safetySetup && !needsPairing" class="setup">
        <div class="setup__card">
          <div class="setup__logo">P</div>
          <h1 class="setup__title">先定个安全档位</h1>
          <p class="setup__desc">
            AI 会读写你电脑上的文件、执行命令。选一档，之后在<b>设置</b>里随时能改。
          </p>
          <button
            v-for="p in safetyPresets"
            :key="p.level"
            class="setup__opt"
            :class="{ 'setup__opt--active': safetyPick === p.level }"
            :disabled="safetyBusy"
            @click="chooseSafety(p.level)"
          >
            <span class="setup__opt-top">
              <span class="setup__opt-title">{{ p.title }}</span>
              <span v-if="safetyPick === p.level" class="setup__opt-badge">当前</span>
            </span>
            <span class="setup__opt-desc">{{ p.desc }}</span>
            <span class="setup__opt-detail">{{ p.detail }}</span>
          </button>
          <p v-if="safetyError" class="setup__err">{{ safetyError }}</p>
          <p class="setup__hint">{{ safetyBusy ? '正在保存…' : '选完即生效，不用重启' }}</p>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
// PomeloZ 根组件 - 支持深色/浅色模式切换
import { onMounted, onUnmounted, computed, watch, ref } from 'vue'
import { useSettingsStore, isDesktopEnv } from './stores/settings'
import { installViewportSync } from './utils/viewport'

const settingsStore = useSettingsStore()

// 主题模式：直接派生自 settingsStore.darkMode（唯一数据源）
// .light 类名与 App.vue 中浅色 CSS 变量块的 .light 选择器对应
const theme = computed<'dark' | 'light'>(() =>
  settingsStore.darkMode ? 'dark' : 'light'
)

// 手机状态栏颜色跟着主题走，避免浅色界面顶一条深色栏
watch(theme, (t) => {
  const color = t === 'dark' ? '#08080A' : '#F7F7F9'
  let meta = document.querySelector('meta[name="theme-color"]')
  if (!meta) {
    meta = document.createElement('meta')
    meta.setAttribute('name', 'theme-color')
    document.head.appendChild(meta)
  }
  meta.setAttribute('content', color)
  document.documentElement.style.colorScheme = t
}, { immediate: true })

// 暴露切换主题的方法，供设置页面调用
const toggleTheme = () => {
  settingsStore.toggleDarkMode()
}

// 提供给全局使用
;window.__pomelozToggleTheme = toggleTheme
;window.__pomelozGetTheme = () => theme.value

// 应用启动时立即加载设置（包括 API Token、backendUrl 等）
// 确保所有页面都能访问到持久化的设置
settingsStore.loadSettings()

// 手机端（非本机）没拿到 token 时先显示配对引导
const needsPairing = computed(() => {
  if (settingsStore.apiToken) return false
  // 电脑端（含打包后的 tauri.localhost）永远不该看到配对墙，token 会自动 bootstrap
  return !isDesktopEnv()
})

const pairCodeInput = ref('')
const pairError = ref('')
const pairBusy = ref(false)

/** 用电脑上显示的 6 位码换 token，换到就落地并重进 */
async function submitPairCode() {
  const code = pairCodeInput.value.replace(/\D/g, '')
  if (code.length !== 6) {
    pairError.value = '配对码是 6 位数字'
    return
  }
  pairBusy.value = true
  pairError.value = ''
  try {
    const base = (settingsStore.backendUrl || '').replace(/\/$/, '')
    const r = await fetch(`${base}/api/auth/pair?code=${encodeURIComponent(code)}`)
    const data = await r.json().catch(() => ({}))
    if (!r.ok) {
      pairError.value =
        r.status === 429 ? '试太多次了，等 5 分钟再试' : (data?.error || '配对码不对或已过期')
      return
    }
    if (data?.token) {
      settingsStore.apiToken = data.token
      await settingsStore.saveSettings()
      window.location.reload()
    }
  } catch {
    pairError.value = '连不上电脑，确认和电脑在同一个 Wi-Fi'
  } finally {
    pairBusy.value = false
  }
}

interface SafetyPreset {
  level: 'strict' | 'normal' | 'relaxed'
  title: string
  desc: string
  detail: string
  flags: Record<string, boolean>
}

// 首启安全档位。三档文案由后端 SAFETY_PRESETS 给，前端不复制一份，
// 免得界面说一套、实际行为另一套。
const safetySetup = ref(false)
const safetyPresets = ref<SafetyPreset[]>([])
const safetyPick = ref('')
const safetyBusy = ref(false)
const safetyError = ref('')

/** 找出和现有开关最接近的一档，用来预选高亮。
 *  只看 safety_level 会骗人：有人把 auto_approve_file_ops 手动关过，
 *  按等级预选等于把他收紧的设置悄悄放松回去。 */
function closestPreset(presets: SafetyPreset[], flags?: Record<string, boolean>): string {
  if (!flags) return ''
  let best = ''
  let bestDiff = Number.POSITIVE_INFINITY
  for (const p of presets) {
    const diff = Object.keys(p.flags).filter(k => !!flags[k] !== !!p.flags[k]).length
    if (diff < bestDiff) {
      bestDiff = diff
      best = p.level
    }
  }
  return best
}

/** 问后端"这个用户选过档没有"。token 是异步 bootstrap 的，所以带重试； */
/** 后端可达但拿不到结果时按"不用问"处理，不给用户弹一个存不进去的模态。 */
async function loadSafetySetup() {
  for (let i = 0; i < 20; i++) {
    try {
      const r = await settingsStore.apiFetch('/safety/setup')
      if (!r.ok) {
        if (r.status !== 401 && r.status !== 403) return
      } else {
        const data = await r.json().catch(() => null)
        if (data && !data.configured && Array.isArray(data.presets) && data.presets.length) {
          safetyPresets.value = data.presets
          safetyPick.value = closestPreset(data.presets, data.current_flags) || data.level || 'normal'
          safetySetup.value = true
        }
        return
      }
    } catch {
      /* 后端还没起 */
    }
    await new Promise(r => setTimeout(r, 400))
  }
}

/** 落盘一档：后端会把 等级 + 三个自动批准开关一起写，这里只同步前端状态 */
async function chooseSafety(level: string) {
  if (safetyBusy.value) return
  safetyBusy.value = true
  safetyError.value = ''
  try {
    const r = await settingsStore.apiFetch('/safety/setup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ level }),
    })
    const data = await r.json().catch(() => ({}))
    if (!r.ok) {
      safetyError.value = String((data as { detail?: string })?.detail || '保存失败，再点一次')
      return
    }
    const applied = ((data as { applied?: Record<string, unknown> })?.applied || {})
    if (applied.safety_level === 'strict' || applied.safety_level === 'normal' || applied.safety_level === 'relaxed') settingsStore.safetyLevel = applied.safety_level
    if (typeof applied.auto_approve_read_only === 'boolean') {
      settingsStore.autoApproveReadOnly = applied.auto_approve_read_only
    }
    if (typeof applied.auto_approve_file_ops === 'boolean') {
      settingsStore.autoApproveFileOps = applied.auto_approve_file_ops
    }
    if (typeof applied.auto_approve_shell === 'boolean') {
      settingsStore.autoApproveShell = applied.auto_approve_shell
    }
    safetyPick.value = level
    safetySetup.value = false
    // 落 localStorage，设置页和下次启动都以这份为准
    await settingsStore.saveSettings()
  } catch {
    safetyError.value = '连不上电脑，确认后端还在跑'
  } finally {
    safetyBusy.value = false
  }
}

// 键盘/可视区同步的清理函数（根组件卸载时还原，避免残留内联高度）
let disposeViewport: (() => void) | null = null
onUnmounted(() => {
  disposeViewport?.()
  disposeViewport = null
})

// 生产环境：启动 Python 后端
onMounted(async () => {
  // 键盘/可视区统一在这里装：每个页面都要用，挂在某个页面里会漏掉别的页面
  disposeViewport = installViewportSync()

  const isTauri = '__TAURI_INTERNALS__' in window
  if (isTauri) {
    try {
      const { invoke } = await import('@tauri-apps/api/core')
      await invoke('start_backend')
      // 等待后端就绪
      for (let i = 0; i < 30; i++) {
        try {
          const r = await fetch('/api/health')
          if (r.ok) break
        } catch {}
        await new Promise(r => setTimeout(r, 500))
      }
    } catch (e) {
      console.error('Failed to start backend:', e)
    }
  }

  // 等 token 就位再问档位，否则请求必 401；手机端还在配对墙时不打扰
  if (!needsPairing.value) {
    for (let i = 0; i < 30 && !settingsStore.apiToken; i++) {
      await new Promise(r => setTimeout(r, 300))
    }
    if (settingsStore.apiToken) void loadSafetySetup()
  }
})
</script>

<style>
/* ========== PomeloZ 设计系统 ==========
   高级灰科技风格 + 柚子绿强调色
   默认深色模式，强调色：柚子绿 #8AAE3C
   五层 surface：纯黑 → 深灰 → 中灰
*/

.pomeloz-app {
  /* 钉在视口上，而不是靠 100vh/100dvh 撑高：
     iOS Safari 不支持 interactive-widget，键盘弹起时 layout viewport 不变，
     若底部元素仍贴 bottom:0，Safari 会把整个可视区往上推去露出输入框，
     于是屏幕顶部露出页面外的底色（就是那条白条）。
     这里改用 fixed + bottom: 键盘高度，等于主动把底边抬到键盘上，Safari 无需上推。 */
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: var(--pomeloz-kb, 0px);
  z-index: 0;
  overflow: hidden;
  background: var(--pomelo-bg);
  color: var(--pomelo-text);
  font-family: 'ChillRound', -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "WenQuanYi Micro Hei", 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}

/* ========== 深色主题（默认）- 高级灰科技风 ========== */
:root {
  /* 强调色 - 柚子绿 */
  --pomelo-primary: #7A9E2E;
  --pomelo-on-primary: #fff;
  --pomelo-primary-container: rgba(122, 158, 46, 0.15);
  --pomelo-on-primary-container: #9DC45A;
  --pomelo-primary-dark: #5E7A24;
  --pomelo-primary-light: #9DC45A;

  /* 次要色 */
  --pomelo-secondary: #8E8E93;
  --pomelo-secondary-container: rgba(142, 142, 147, 0.15);

  /* 五层 Surface - 每层至少差 6% 亮度，暗光下也能看出边界 */
  --pomelo-surface-lowest: #000000;
  --pomelo-surface-low: #101012;
  --pomelo-surface: #161618;
  --pomelo-surface-high: #1E1E21;
  --pomelo-surface-highest: #2A2A2E;

  /* 背景 - 深黑（不用纯黑，避免 OLED 上卡片"浮不起来"） */
  --pomelo-bg: #08080A;
  --pomelo-bg-gradient: linear-gradient(180deg, #08080A 0%, #101012 100%);

  /* 浮层 / 卡片（之前缺这三个令牌，所有引用都掉到 fallback 的深色值上） */
  --pomelo-bg-elevated: #1E1E21;
  --pomelo-bg-soft: rgba(255, 255, 255, 0.06);
  --pomelo-surface-card: #161618;
  --pomelo-green: #8AAE3C; /* 旧代码里的别名，统一指回主色系 */

  /* 字号阶梯 - 只有 5 档，别再写 11.5px 这种 */
  --pomelo-fs-xs: 12px;
  --pomelo-fs-sm: 13px;
  --pomelo-fs-callout: 14px;
  --pomelo-fs-base: 15px;
  --pomelo-fs-md: 17px;
  --pomelo-fs-lg: 22px;

  /* 行高 / 间距 */
  --pomelo-lh-base: 1.72;
  --pomelo-lh-tight: 1.4;
  --pomelo-space-1: 4px;
  --pomelo-space-2: 8px;
  --pomelo-space-3: 12px;
  --pomelo-space-4: 16px;
  --pomelo-space-5: 24px;

  /* 文字 */
  --pomelo-text: #FFFFFF;
  --pomelo-text-secondary: #EBEBF5;
  --pomelo-text-tertiary: #8E8E93;

  /* 边框/轮廓 */
  --pomelo-border: #2E2E32;
  --pomelo-outline: #48484A;
  --pomelo-outline-variant: #3A3A3E;

  /* 状态色 */
  --pomelo-success: #30D158;
  --pomelo-warning: #FF9F0A;
  --pomelo-danger: #FF453A;
  --pomelo-error: #FF453A;
  --pomelo-error-container: rgba(255, 69, 58, 0.15);

  /* 毛玻璃 */
  --pomelo-glass-bg: rgba(28, 28, 30, 0.7);
  --pomelo-glass-bg-strong: rgba(28, 28, 30, 0.9);
  --pomelo-glass-border: rgba(255, 255, 255, 0.08);
  --pomelo-glass-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
  --pomelo-glass-blur: blur(20px) saturate(180%);

  /* 阴影 */
  --pomelo-shadow-sm: 0 1px 3px rgba(0,0,0,0.4);
  --pomelo-shadow-md: 0 4px 12px rgba(0,0,0,0.5);
  --pomelo-shadow-lg: 0 8px 24px rgba(0,0,0,0.6);
  --pomelo-shadow-primary: 0 4px 16px rgba(122, 158, 46, 0.28);

  /* 圆角 */
  --pomelo-radius-sm: 8px;
  --pomelo-radius-md: 12px;
  --pomelo-radius-lg: 16px;
  --pomelo-radius-xl: 20px;
  --pomelo-radius-full: 9999px;

  /* 卡片顶部的 1px 高光：暗色下让浮层和背景拉开层次，比继续加亮度更轻 */
  --pomelo-highlight-inset: inset 0 1px 0 rgba(255, 255, 255, 0.06);

  /* 层级 - 别再随手写 9999/10001，冲突了很难查 */
  --pomelo-z-base: 1;
  --pomelo-z-dropdown: 20;
  --pomelo-z-sticky: 40;
  --pomelo-z-header: 100;
  --pomelo-z-drawer: 300;
  --pomelo-z-overlay: 1000;
  --pomelo-z-modal: 1100;
  --pomelo-z-toast: 2000;
  --pomelo-z-top: 2100;

  /* 动画 */
  --pomelo-transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);
  --pomelo-transition-slow: all 0.4s cubic-bezier(0.4, 0, 0.2, 1);
}

/* ========== 浅色主题 ========== */
.light {
  --pomelo-primary: #8AAE3C;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(138, 174, 60, 0.1);
  --pomelo-on-primary-container: #6B8A28;
  --pomelo-primary-dark: #6B8A28;
  --pomelo-primary-light: #A8C663;

  --pomelo-secondary: #8E8E93;
  --pomelo-secondary-container: rgba(142, 142, 147, 0.12);

  --pomelo-surface-lowest: #FFFFFF;
  --pomelo-surface-low: #F7F7F9;
  --pomelo-surface: #F2F2F4;
  --pomelo-surface-high: #FFFFFF;
  --pomelo-surface-highest: #E8E8EB;

  --pomelo-bg: #F7F7F9;
  --pomelo-bg-gradient: linear-gradient(180deg, #F7F7F9 0%, #FFFFFF 100%);

  /* 浅色下浮层/卡片必须是白的，否则会出现"黑卡片黑字" */
  --pomelo-bg-elevated: #FFFFFF;
  --pomelo-bg-soft: rgba(0, 0, 0, 0.04);
  --pomelo-surface-card: #FFFFFF;
  --pomelo-green: #8AAE3C;

  --pomelo-text: #1C1C1E;
  --pomelo-text-secondary: #3A3A3C;
  --pomelo-text-tertiary: #6E6E73;

  --pomelo-border: #E3E3E8;
  --pomelo-outline: #C7C7CC;
  --pomelo-outline-variant: #D8D8DD;

  --pomelo-glass-bg: rgba(255, 255, 255, 0.7);
  --pomelo-glass-bg-strong: rgba(255, 255, 255, 0.9);
  --pomelo-glass-border: rgba(0, 0, 0, 0.06);
  --pomelo-glass-shadow: 0 8px 32px rgba(0, 0, 0, 0.08);

  --pomelo-shadow-sm: 0 1px 3px rgba(0,0,0,0.06);
  --pomelo-shadow-md: 0 4px 12px rgba(0,0,0,0.08);
  --pomelo-shadow-lg: 0 8px 24px rgba(0,0,0,0.1);
  --pomelo-shadow-primary: 0 4px 16px rgba(138, 174, 60, 0.2);
}

/* ========== Liquid Glass 通用类 ========== */
.glass {
  background: var(--pomelo-glass-bg);
  backdrop-filter: var(--pomelo-glass-blur);
  -webkit-backdrop-filter: var(--pomelo-glass-blur);
  border: 1px solid var(--pomelo-glass-border);
  box-shadow: var(--pomelo-glass-shadow);
}

.glass-strong {
  background: var(--pomelo-glass-bg-strong);
  backdrop-filter: var(--pomelo-glass-blur);
  -webkit-backdrop-filter: var(--pomelo-glass-blur);
  border: 1px solid var(--pomelo-glass-border);
}

/* 滚动条美化 */
::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
::-webkit-scrollbar-track {
  background: transparent;
}
::-webkit-scrollbar-thumb {
  background: var(--pomelo-border);
  border-radius: var(--pomelo-radius-full);
}
::-webkit-scrollbar-thumb:hover {
  background: var(--pomelo-primary);
}

/* 选中文字 */
::selection {
  background: var(--pomelo-primary-container);
  color: var(--pomelo-on-primary-container);
}

/* ========== 配对引导（手机首次连接） ========== */
.pairing {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100%;
  padding: 24px;
  background: var(--pomelo-surface-lowest);
}
.pairing__card {
  width: 100%;
  max-width: 340px;
  padding: 32px 24px 28px;
  text-align: center;
  border-radius: var(--pomelo-radius-xl);
  background: var(--pomelo-surface-card);
  border: 1px solid var(--pomelo-border);
  box-shadow: var(--pomelo-shadow-lg);
}
.pairing__logo {
  width: 56px;
  height: 56px;
  margin: 0 auto 18px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--pomelo-radius-lg);
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
  font-size: 28px;
  font-weight: 600;
}
.pairing__title {
  margin: 0 0 10px;
  font-size: var(--pomelo-fs-md);
  color: var(--pomelo-text);
}
.pairing__desc {
  margin: 0 0 22px;
  font-size: var(--pomelo-fs-sm);
  line-height: 1.7;
  color: var(--pomelo-text-tertiary);
}
.pairing__desc b {
  color: var(--pomelo-text-secondary);
  font-weight: 500;
}
.pairing__input {
  width: 100%;
  padding: 14px 12px;
  margin-bottom: 12px;
  border-radius: var(--pomelo-radius-md);
  border: 1px solid var(--pomelo-border);
  background: var(--pomelo-surface-low);
  color: var(--pomelo-text);
  /* 16px 是 iOS 不自动放大的底线 */
  font-size: 16px;
  letter-spacing: 8px;
  text-align: center;
  font-variant-numeric: tabular-nums;
  box-sizing: border-box;
}
.pairing__input:focus {
  outline: none;
  border-color: var(--pomelo-primary);
  box-shadow: 0 0 0 3px var(--pomelo-primary-container);
}
.pairing__input::placeholder {
  color: var(--pomelo-text-tertiary);
  letter-spacing: 4px;
}
.pairing__err {
  margin: -4px 0 10px;
  font-size: var(--pomelo-fs-sm);
  color: #ff6b6b;
}
.pairing__hint {
  margin: 14px 0 0;
  font-size: var(--pomelo-fs-xs);
  line-height: 1.6;
  color: var(--pomelo-text-tertiary);
}
.pairing__btn {
  width: 100%;
  padding: 12px;
  border: none;
  border-radius: var(--pomelo-radius-full);
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
  font-size: var(--pomelo-fs-base);
  cursor: pointer;
}
.pairing__btn:active {
  opacity: 0.85;
}

/* ========== 首启安全档位 ========== */
.setup {
  position: fixed;
  inset: 0;
  z-index: var(--pomelo-z-modal);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: var(--pomelo-surface-lowest);
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}
.setup__card {
  width: 100%;
  max-width: 360px;
  margin: auto;
  padding: 26px 20px 20px;
  text-align: center;
  border-radius: var(--pomelo-radius-xl);
  background: var(--pomelo-surface-card);
  border: 1px solid var(--pomelo-border);
  box-shadow: var(--pomelo-shadow-lg);
  box-sizing: border-box;
}
.setup__logo {
  width: 44px;
  height: 44px;
  margin: 0 auto 14px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--pomelo-radius-md);
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
  font-size: 22px;
  font-weight: 600;
}
.setup__title {
  margin: 0 0 8px;
  font-size: var(--pomelo-fs-md);
  color: var(--pomelo-text);
}
.setup__desc {
  margin: 0 0 18px;
  font-size: var(--pomelo-fs-sm);
  line-height: 1.7;
  color: var(--pomelo-text-tertiary);
}
.setup__desc b {
  color: var(--pomelo-text-secondary);
  font-weight: 500;
}
.setup__opt {
  display: block;
  width: 100%;
  margin-bottom: 10px;
  padding: 13px 14px;
  text-align: left;
  border-radius: var(--pomelo-radius-md);
  border: 1px solid var(--pomelo-border);
  background: var(--pomelo-surface-low);
  color: var(--pomelo-text);
  font-family: inherit;
  cursor: pointer;
  transition: var(--pomelo-transition);
  box-sizing: border-box;
  -webkit-tap-highlight-color: transparent;
}
.setup__opt:active {
  transform: scale(0.99);
}
.setup__opt--active {
  border-color: var(--pomelo-primary);
  background: var(--pomelo-primary-container);
}
.setup__opt:disabled {
  opacity: 0.6;
}
.setup__opt-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 4px;
}
.setup__opt-title {
  font-size: var(--pomelo-fs-base);
  font-weight: 600;
}
.setup__opt-badge {
  padding: 1px 7px;
  border-radius: var(--pomelo-radius-full);
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
  font-size: var(--pomelo-fs-xs);
}
.setup__opt-desc {
  display: block;
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text-secondary);
}
.setup__opt-detail {
  display: block;
  margin-top: 5px;
  font-size: var(--pomelo-fs-xs);
  line-height: 1.6;
  color: var(--pomelo-text-tertiary);
}
.setup__err {
  margin: 2px 0 8px;
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-error);
}
.setup__hint {
  margin: 6px 0 0;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
}
</style>
