/**
 * 软键盘 / 可视区换算（纯函数，方便单测）
 *
 * 背景：全屏应用的高度只能来自"当前可视区"。
 * - 安卓 Chrome 带 interactive-widget=resizes-content 时，键盘直接缩小布局视口，
 *   innerHeight 跟着变小，算出来的键盘高度≈0，交给 CSS 的 fixed 就够了。
 * - iOS Safari / 老 WebView 不缩布局视口，只缩 visualViewport，
 *   这时必须把键盘高度交给容器 bottom，主动抬起来，否则 Safari 会把可视区上推、顶部露白。
 * - 如果某台设备连 visualViewport 都不按预期变化，就退到"唯一真源"：
 *   直接把容器高度钉成可视区高度。
 */

export interface ViewportPlan {
  /** 键盘占掉的高度（px），未打开为 0 */
  kb: number
  /** 键盘是否打开 */
  open: boolean
  /** >0 表示需要 JS 钉死容器高度（CSS 没跟上时自愈），0 表示交给 CSS */
  pinHeight: number
  /** 容器顶部的补偿量（Safari 把可视区上推时用），0 表示不用管 */
  pinTop: number
}

export interface ViewportInput {
  innerHeight: number
  vvHeight: number
  vvOffsetTop: number
  scale: number
  /** 容器当前实际高度 */
  appHeight: number
}

const IDLE: ViewportPlan = { kb: 0, open: false, pinHeight: 0, pinTop: 0 }

/** 键盘高度至少 80px 才算"真的开了"：地址栏收缩、工具栏变化都在几十像素以内 */
const MIN_KB = 80
/** 超过视口 60% 基本是双指缩放或异常值，宁可不动 */
const MAX_KB_RATIO = 0.6
/** 容器高度和可视区差 4px 以上才认为 CSS 没对齐，避免布局亚像素抖动 */
const PIN_TOLERANCE = 4

export function planViewport(o: ViewportInput): ViewportPlan {
  if (!(o.innerHeight > 0) || !(o.vvHeight > 0)) return IDLE
  // 双指缩放时 vvHeight 也会变小，别把它当键盘
  if (o.scale > 1.05) return IDLE

  const kb = Math.max(0, Math.round(o.innerHeight - o.vvHeight))
  const open = kb >= MIN_KB && kb < o.innerHeight * MAX_KB_RATIO
  if (!open) return IDLE

  // 键盘开时，可视区本该有的高度
  const want = o.innerHeight - kb
  const off = Math.abs(Math.round(o.appHeight) - want)
  return {
    kb,
    open: true,
    pinHeight: off > PIN_TOLERANCE ? want : 0,
    pinTop: o.vvOffsetTop > 2 ? Math.round(o.vvOffsetTop) : 0,
  }
}

/** 键盘开/关时广播，页面各自决定要不要跟着滚动 */
export const KB_EVENT = 'pomeloz:viewport'

/** 把一次计算结果落到 DOM 上；返回新的"是否由 JS 钉着高度"状态 */
export function applyViewportPlan(
  plan: ViewportPlan,
  app: HTMLElement | null,
  pinned: boolean,
): boolean {
  document.documentElement.style.setProperty('--pomeloz-kb', plan.open ? `${plan.kb}px` : '0px')
  document.documentElement.style.setProperty(
    '--pomeloz-inset-bottom',
    plan.open ? '0px' : 'env(safe-area-inset-bottom, 0px)',
  )
  document.body.classList.toggle('kb-open', plan.open)

  if (!app) return pinned

  if (!plan.open) {
    // 键盘收起：把内联样式还回去，恢复纯 CSS 布局
    if (pinned) {
      app.style.height = ''
      app.style.top = ''
      app.style.bottom = ''
      return false
    }
    return pinned
  }

  if (plan.pinHeight) {
    app.style.height = `${plan.pinHeight}px`
    app.style.bottom = 'auto'
    app.style.top = plan.pinTop ? `${plan.pinTop}px` : '0px'
    return true
  }
  if (pinned && plan.pinTop) app.style.top = `${plan.pinTop}px`
  return pinned
}

/** 复位：键盘状态不能跨页面残留，否则设置页会莫名其妙矮一截 */
export function resetViewport() {
  const root = document.documentElement
  root.style.removeProperty('--pomeloz-kb')
  root.style.removeProperty('--pomeloz-inset-bottom')
  document.body.classList.remove('kb-open')
  const app = document.querySelector('.pomeloz-app') as HTMLElement | null
  if (app) {
    app.style.height = ''
    app.style.top = ''
    app.style.bottom = ''
  }
}

/**
 * 全局只装一次（App 里装），所有页面共享。
 * 以前挂在 ChatView 上，结果设置页、历史抽屉里的输入框没有这层保护，
 * iOS 上照样会把可视区往上推、顶部露白。
 */
export function installViewportSync(): () => void {
  const vv = window.visualViewport
  if (!vv) return () => {}

  let raf = 0
  let pinned = false
  let prevOpen = false

  const run = () => {
    raf = 0
    const app = document.querySelector('.pomeloz-app') as HTMLElement | null
    const plan = planViewport({
      innerHeight: window.innerHeight,
      vvHeight: vv.height,
      vvOffsetTop: vv.offsetTop,
      scale: vv.scale,
      appHeight: app ? app.getBoundingClientRect().height : 0,
    })
    pinned = applyViewportPlan(plan, app, pinned)
    // 只在"刚弹出/刚收起"时广播，避免每次抖动都去滚动列表
    if (plan.open !== prevOpen) {
      prevOpen = plan.open
      window.dispatchEvent(new CustomEvent(KB_EVENT, { detail: plan }))
    }
  }
  const schedule = () => {
    if (!raf) raf = requestAnimationFrame(run)
  }

  vv.addEventListener('resize', schedule)
  vv.addEventListener('scroll', schedule)
  window.addEventListener('orientationchange', schedule)
  schedule()

  return () => {
    vv.removeEventListener('resize', schedule)
    vv.removeEventListener('scroll', schedule)
    window.removeEventListener('orientationchange', schedule)
    if (raf) cancelAnimationFrame(raf)
    resetViewport()
  }
}
