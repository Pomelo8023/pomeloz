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
      <!-- 移动端底部导航（桌面端 CSS 隐藏） -->
      <MobileTabBar v-if="!safetySetup" />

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
import MobileTabBar from './components/MobileTabBar.vue'

const settingsStore = useSettingsStore()

// 主题模式：直接派生自 settingsStore.darkMode（唯一数据源）
// .light 类名与 App.vue 中浅色 CSS 变量块的 .light 选择器对应
const theme = computed<'dark' | 'light'>(() =>
  settingsStore.darkMode ? 'dark' : 'light'
)

// 手机状态栏颜色跟着主题走，避免浅色界面顶一条深色栏
watch(theme, (t) => {
  const color = t === 'dark' ? '#0A0C11' : '#F7F5F1'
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
  background-color: var(--pomelo-bg);
  /* 环境光：左上主题色、右上青绿、底部淡紫 + 极淡点阵纹理（跟随主题色自动变）。各页面根容器设为透明后透出来 */
  background-image:
    radial-gradient(920px 540px at 10% -10%, color-mix(in srgb, var(--pomelo-primary) 17%, transparent), transparent 62%),
    radial-gradient(760px 500px at 102% 14%, color-mix(in srgb, var(--pomelo-accent-mint) 7%, transparent), transparent 66%),
    radial-gradient(820px 560px at 50% 112%, color-mix(in srgb, var(--pomelo-accent-violet) 8%, transparent), transparent 70%),
    radial-gradient(rgba(255, 255, 255, 0.05) 1px, transparent 1.3px);
  background-size: auto, auto, auto, 24px 24px;
  background-repeat: no-repeat, no-repeat, no-repeat, repeat;
  background-position: 0 0, 0 0, 0 0, 0 0;
  color: var(--pomelo-text);
  font-family: 'ChillRound', -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "WenQuanYi Micro Hei", 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
}

/* 浅色主题：暖纸底 + 主题色淡光晕 + 暖灰点阵 */
.pomeloz-app.light {
  background-color: var(--pomelo-bg);
  background-image:
    radial-gradient(900px 520px at 8% -8%, color-mix(in srgb, var(--pomelo-primary) 14%, transparent), transparent 62%),
    radial-gradient(720px 480px at 104% 10%, color-mix(in srgb, var(--pomelo-accent-mint) 10%, transparent), transparent 66%),
    radial-gradient(760px 520px at 50% 112%, color-mix(in srgb, var(--pomelo-accent-violet) 6%, transparent), transparent 70%),
    radial-gradient(rgba(31, 28, 24, 0.07) 1px, transparent 1.3px);
  background-size: auto, auto, auto, 24px 24px;
  background-repeat: no-repeat, no-repeat, no-repeat, repeat;
  background-position: 0 0, 0 0, 0 0, 0 0;
}

/* ========== 深色主题（默认）- 高级灰科技风 ========== */
:root {
  /* 强调色 - 默认柚子绿（还原最初主题色；可在 设置 → 外观 里切换，见文末主题色覆盖块） */
  --pomelo-primary: #7A9E2E;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(122, 158, 46, 0.16);
  --pomelo-on-primary-container: #9DC45A;
  --pomelo-primary-dark: #5E7A24;
  --pomelo-primary-light: #9DC45A;

  /* 品牌渐变 / 辅助色（供按钮、标题高亮、卡片点缀使用） */
  --pomelo-grad-primary: linear-gradient(135deg, #9DC45A 0%, #6E9228 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(157, 196, 90, 0.18), rgba(110, 146, 40, 0.12));
  --pomelo-accent-amber: #FFC24D;
  --pomelo-accent-mint: #6FD8B0;
  --pomelo-accent-violet: #9B8CFF;
  --pomelo-accent-sky: #63B8FF;

  /* 次要色 */
  --pomelo-secondary: #8A93A6;
  --pomelo-secondary-container: rgba(138, 147, 166, 0.15);

  /* 五层 Surface - 冷调墨黑，每层亮度差 ≥6%，暗光下层次清晰 */
  --pomelo-surface-lowest: #06070A;
  --pomelo-surface-low: #0F1218;
  --pomelo-surface: #141821;
  --pomelo-surface-high: #1B202B;
  --pomelo-surface-highest: #252B39;

  /* 背景 - 深空墨黑（不用纯黑，避免 OLED 上卡片"浮不起来"） */
  --pomelo-bg: #0A0C11;
  --pomelo-bg-gradient: linear-gradient(180deg, #0A0C11 0%, #0E1118 100%);

  /* 浮层 / 卡片（之前缺这三个令牌，所有引用都掉到 fallback 的深色值上） */
  --pomelo-bg-elevated: #1B202B;
  --pomelo-bg-soft: rgba(255, 255, 255, 0.055);
  --pomelo-surface-card: #141821;
  --pomelo-green: #8FCB6B; /* 旧代码里的别名，统一指回主色系 */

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
  --pomelo-text: #F5F7FB;
  --pomelo-text-secondary: #C9D0DD;
  --pomelo-text-tertiary: #858FA3;

  /* 边框/轮廓 */
  --pomelo-border: #252B38;
  --pomelo-outline: #3B4558;
  --pomelo-outline-variant: #2E3646;

  /* 状态色 */
  --pomelo-success: #4ADE80;
  --pomelo-warning: #FFB547;
  --pomelo-danger: #FF5A4E;
  --pomelo-error: #FF5A4E;
  --pomelo-error-container: rgba(255, 90, 78, 0.15);

  /* 毛玻璃 */
  --pomelo-glass-bg: rgba(15, 18, 25, 0.72);
  --pomelo-glass-bg-strong: rgba(12, 15, 21, 0.92);
  --pomelo-glass-border: rgba(255, 255, 255, 0.08);
  --pomelo-glass-shadow: 0 10px 36px rgba(0, 0, 0, 0.5);
  --pomelo-glass-blur: blur(20px) saturate(180%);

  /* 阴影 */
  --pomelo-shadow-sm: 0 1px 3px rgba(0, 0, 0, 0.45);
  --pomelo-shadow-md: 0 6px 18px rgba(0, 0, 0, 0.45);
  --pomelo-shadow-lg: 0 16px 44px rgba(0, 0, 0, 0.55);
  --pomelo-shadow-primary: 0 6px 20px rgba(122, 158, 46, 0.30);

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

/* ========== 浅色主题 - 暖纸白 + 柚子绿 ========== */
.light {
  --pomelo-primary: #8AAE3C;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(138, 174, 60, 0.12);
  --pomelo-on-primary-container: #6B8A28;
  --pomelo-primary-dark: #6B8A28;
  --pomelo-primary-light: #A8C663;
  --pomelo-grad-primary: linear-gradient(135deg, #A8C663 0%, #7A9E2E 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(168, 198, 99, 0.16), rgba(122, 158, 46, 0.10));
  --pomelo-accent-amber: #E8A020;
  --pomelo-accent-mint: #2FA57B;
  --pomelo-accent-violet: #7A6AE0;
  --pomelo-accent-sky: #2F8FE0;

  --pomelo-secondary: #8A8178;
  --pomelo-secondary-container: rgba(138, 129, 120, 0.12);

  --pomelo-surface-lowest: #FFFFFF;
  --pomelo-surface-low: #FAF8F5;
  --pomelo-surface: #F4F1EC;
  --pomelo-surface-high: #FFFFFF;
  --pomelo-surface-highest: #ECE7DF;

  --pomelo-bg: #F7F5F1;
  --pomelo-bg-gradient: linear-gradient(180deg, #F9F7F3 0%, #F4F1EB 100%);

  /* 浅色下浮层/卡片必须是白的，否则会出现"黑卡片黑字" */
  --pomelo-bg-elevated: #FFFFFF;
  --pomelo-bg-soft: rgba(31, 28, 24, 0.045);
  --pomelo-surface-card: #FFFFFF;
  --pomelo-green: #5C9E3F;

  --pomelo-text: #1F1C18;
  --pomelo-text-secondary: #45403A;
  --pomelo-text-tertiary: #8A8178;

  --pomelo-border: #E9E2D8;
  --pomelo-outline: #D2C8BA;
  --pomelo-outline-variant: #DED5C8;

  --pomelo-danger: #E5483B;
  --pomelo-error: #E5483B;
  --pomelo-error-container: rgba(229, 72, 59, 0.10);

  --pomelo-glass-bg: rgba(255, 255, 255, 0.78);
  --pomelo-glass-bg-strong: rgba(255, 255, 255, 0.94);
  --pomelo-glass-border: rgba(31, 28, 24, 0.07);
  --pomelo-glass-shadow: 0 10px 36px rgba(80, 60, 40, 0.10);

  --pomelo-shadow-sm: 0 1px 3px rgba(80, 60, 40, 0.06);
  --pomelo-shadow-md: 0 6px 18px rgba(80, 60, 40, 0.09);
  --pomelo-shadow-lg: 0 16px 44px rgba(80, 60, 40, 0.13);
  --pomelo-shadow-primary: 0 6px 20px rgba(138, 174, 60, 0.22);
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

/* ========== 品牌升级：渐变徽标 / 主按钮 ========== */
.pairing__logo,
.setup__logo {
  background: var(--pomelo-grad-primary);
  box-shadow: var(--pomelo-shadow-primary);
}
.pairing__btn {
  background: var(--pomelo-grad-primary);
  font-weight: 600;
  box-shadow: var(--pomelo-shadow-primary);
  transition: transform 0.15s ease, box-shadow 0.15s ease, filter 0.15s ease;
}
.pairing__btn:hover:not(:disabled) {
  filter: brightness(1.06);
}
.pairing__btn:active:not(:disabled) {
  transform: scale(0.98);
}
/* 配对页 / 安全档位弹层：卡片带玻璃质感与高光边 */
.pairing {
  background:
    radial-gradient(600px 380px at 15% 0%, color-mix(in srgb, var(--pomelo-primary) 16%, transparent), transparent 65%),
    radial-gradient(520px 360px at 100% 100%, rgba(155, 140, 255, 0.10), transparent 70%),
    var(--pomelo-surface-lowest);
}
.pairing__card,
.setup__card {
  background: var(--pomelo-surface-card);
  box-shadow: var(--pomelo-shadow-lg), var(--pomelo-highlight-inset);
}
.setup {
  background:
    radial-gradient(640px 420px at 12% 0%, color-mix(in srgb, var(--pomelo-primary) 16%, transparent), transparent 65%),
    radial-gradient(560px 380px at 100% 100%, rgba(111, 216, 176, 0.08), transparent 70%),
    var(--pomelo-surface-lowest);
}
.setup__opt {
  background: var(--pomelo-surface-low);
}
.setup__opt--active {
  background: var(--pomelo-grad-primary-soft);
  box-shadow: 0 0 0 1px var(--pomelo-primary) inset;
}

/* ========== 主题色切换（设置 → 外观） ==========
   html[data-accent] 由 settings store 写入；green 即上面的 :root / .light 默认值。
   每个主题色同时定义深色(:root[data-accent])与浅色(.light[data-accent])两套，浅色块必须排在后面前者才会被覆盖。 */
:root[data-accent="orange"] {
  --pomelo-primary: #F26B2A;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(242, 107, 42, 0.16);
  --pomelo-on-primary-container: #FFB47A;
  --pomelo-primary-dark: #C94F1A;
  --pomelo-primary-light: #FFA15C;
  --pomelo-grad-primary: linear-gradient(135deg, #FF9A4D 0%, #F25B2A 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(255, 154, 77, 0.18), rgba(242, 91, 42, 0.12));
  --pomelo-shadow-primary: 0 6px 20px rgba(242, 107, 42, 0.32);
}
.light[data-accent="orange"] {
  --pomelo-primary: #E85D1F;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(232, 93, 31, 0.10);
  --pomelo-on-primary-container: #A6430E;
  --pomelo-primary-dark: #B8470F;
  --pomelo-primary-light: #F5843F;
  --pomelo-grad-primary: linear-gradient(135deg, #FF8D45 0%, #E8551D 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(255, 141, 69, 0.14), rgba(232, 85, 29, 0.08));
  --pomelo-shadow-primary: 0 6px 20px rgba(232, 93, 31, 0.24);
}

:root[data-accent="blue"] {
  --pomelo-primary: #4E9CF5;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(78, 156, 245, 0.16);
  --pomelo-on-primary-container: #9CCBFF;
  --pomelo-primary-dark: #2E75C9;
  --pomelo-primary-light: #7DBBFF;
  --pomelo-grad-primary: linear-gradient(135deg, #7DBBFF 0%, #3B82E0 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(125, 187, 255, 0.18), rgba(59, 130, 224, 0.12));
  --pomelo-shadow-primary: 0 6px 20px rgba(78, 156, 245, 0.32);
}
.light[data-accent="blue"] {
  --pomelo-primary: #2F7FD6;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(47, 127, 214, 0.10);
  --pomelo-on-primary-container: #1D5CA3;
  --pomelo-primary-dark: #1D5CA3;
  --pomelo-primary-light: #5C9FE8;
  --pomelo-grad-primary: linear-gradient(135deg, #5C9FE8 0%, #2B74C9 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(92, 159, 232, 0.14), rgba(43, 116, 201, 0.08));
  --pomelo-shadow-primary: 0 6px 20px rgba(47, 127, 214, 0.24);
}

:root[data-accent="purple"] {
  --pomelo-primary: #A78BFA;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(167, 139, 250, 0.16);
  --pomelo-on-primary-container: #D6C7FF;
  --pomelo-primary-dark: #7C5CE0;
  --pomelo-primary-light: #C3AEFF;
  --pomelo-grad-primary: linear-gradient(135deg, #C3AEFF 0%, #8B6BF0 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(195, 174, 255, 0.18), rgba(139, 107, 240, 0.12));
  --pomelo-shadow-primary: 0 6px 20px rgba(167, 139, 250, 0.32);
}
.light[data-accent="purple"] {
  --pomelo-primary: #7C5CE0;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(124, 92, 224, 0.10);
  --pomelo-on-primary-container: #5B3EB8;
  --pomelo-primary-dark: #5B3EB8;
  --pomelo-primary-light: #A48CF0;
  --pomelo-grad-primary: linear-gradient(135deg, #A48CF0 0%, #7556D6 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(164, 140, 240, 0.14), rgba(117, 86, 214, 0.08));
  --pomelo-shadow-primary: 0 6px 20px rgba(124, 92, 224, 0.24);
}

:root[data-accent="gray"] {
  --pomelo-primary: #A9B4C4;
  --pomelo-on-primary: #0E1118;
  --pomelo-primary-container: rgba(169, 180, 196, 0.16);
  --pomelo-on-primary-container: #D5DCE8;
  --pomelo-primary-dark: #7E8A9C;
  --pomelo-primary-light: #C9D2DF;
  --pomelo-grad-primary: linear-gradient(135deg, #C9D2DF 0%, #8E9AAC 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(201, 210, 223, 0.16), rgba(142, 154, 172, 0.10));
  --pomelo-shadow-primary: 0 6px 20px rgba(0, 0, 0, 0.35);
}
.light[data-accent="gray"] {
  --pomelo-primary: #5F6B7C;
  --pomelo-on-primary: #FFFFFF;
  --pomelo-primary-container: rgba(95, 107, 124, 0.10);
  --pomelo-on-primary-container: #3E4755;
  --pomelo-primary-dark: #3E4755;
  --pomelo-primary-light: #8C97A8;
  --pomelo-grad-primary: linear-gradient(135deg, #8C97A8 0%, #5F6B7C 100%);
  --pomelo-grad-primary-soft: linear-gradient(135deg, rgba(140, 151, 168, 0.14), rgba(95, 107, 124, 0.08));
  --pomelo-shadow-primary: 0 6px 20px rgba(95, 107, 124, 0.22);
}
</style>
