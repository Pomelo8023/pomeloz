import { describe, it, expect, afterEach } from 'vitest'
import { planViewport, applyViewportPlan, resetViewport } from '../viewport'

const base = { innerHeight: 1000, vvHeight: 1000, vvOffsetTop: 0, scale: 1, appHeight: 1000 }

describe('键盘/视口换算', () => {
  it('键盘没开：什么都不做', () => {
    expect(planViewport(base)).toEqual({ kb: 0, open: false, pinHeight: 0, pinTop: 0 })
  })

  it('安卓 resizes-content：布局视口已缩，算不出键盘，交给 CSS', () => {
    // 键盘 380px，浏览器同时把 innerHeight 缩到 620
    const p = planViewport({ ...base, innerHeight: 620, vvHeight: 620, appHeight: 620 })
    expect(p).toEqual({ kb: 0, open: false, pinHeight: 0, pinTop: 0 })
  })

  it('iOS：布局视口不变，只缩可视区 → 抬 bottom', () => {
    const p = planViewport({ ...base, innerHeight: 1000, vvHeight: 620, appHeight: 620 })
    expect(p.open).toBe(true)
    expect(p.kb).toBe(380)
    // CSS 的 bottom 已把容器压到 620，不需要再钉高度
    expect(p.pinHeight).toBe(0)
  })

  it('CSS 没生效（容器还是满高）→ 自愈钉高度', () => {
    const p = planViewport({ ...base, innerHeight: 1000, vvHeight: 620, appHeight: 1000 })
    expect(p.pinHeight).toBe(620)
  })

  it('Safari 把可视区上推 → 补 top', () => {
    const p = planViewport({ ...base, innerHeight: 1000, vvHeight: 620, vvOffsetTop: 96, appHeight: 620 })
    expect(p.pinTop).toBe(96)
  })

  it('双指缩放不当键盘', () => {
    const p = planViewport({ ...base, vvHeight: 500, scale: 2 })
    expect(p).toEqual({ kb: 0, open: false, pinHeight: 0, pinTop: 0 })
  })

  it('键盘高度离谱（超过 60% 视口）按异常处理', () => {
    const p = planViewport({ ...base, vvHeight: 200, appHeight: 200 })
    expect(p.open).toBe(false)
  })

  it('地址栏收缩十几像素不算键盘', () => {
    const p = planViewport({ ...base, vvHeight: 940, appHeight: 940 })
    expect(p.open).toBe(false)
  })

  it('容器高度差在 4px 内不折腾', () => {
    const p = planViewport({ ...base, vvHeight: 620, appHeight: 623 })
    expect(p.pinHeight).toBe(0)
  })
})

describe('把计划落到 DOM', () => {
  const app = document.createElement('div')
  app.className = 'pomeloz-app'
  document.body.appendChild(app)

  afterEach(() => {
    resetViewport()
    app.removeAttribute('style')
  })

  it('键盘关：写变量、清内联样式', () => {
    document.documentElement.style.setProperty('--pomeloz-kb', '380px')
    app.style.height = '620px'
    const pinned = applyViewportPlan({ kb: 0, open: false, pinHeight: 0, pinTop: 0 }, app, true)
    expect(pinned).toBe(false)
    expect(document.documentElement.style.getPropertyValue('--pomeloz-kb')).toBe('0px')
    expect(app.style.height).toBe('')
  })

  it('键盘开且 CSS 没对齐：钉高度并标记为已钉', () => {
    const pinned = applyViewportPlan({ kb: 380, open: true, pinHeight: 620, pinTop: 0 }, app, false)
    expect(pinned).toBe(true)
    expect(app.style.height).toBe('620px')
    expect(app.style.bottom).toBe('auto')
    expect(app.style.top).toBe('0px')
    expect(document.documentElement.style.getPropertyValue('--pomeloz-kb')).toBe('380px')
    expect(document.body.classList.contains('kb-open')).toBe(true)
  })

  it('键盘开但 CSS 已对齐：不写内联，避免和浏览器抢高度', () => {
    const pinned = applyViewportPlan({ kb: 380, open: true, pinHeight: 0, pinTop: 0 }, app, false)
    expect(pinned).toBe(false)
    expect(app.style.height).toBe('')
  })

  it('reset 会把残留的内联高度和变量都清掉（换页面不串味）', () => {
    applyViewportPlan({ kb: 380, open: true, pinHeight: 620, pinTop: 0 }, app, false)
    resetViewport()
    expect(app.style.height).toBe('')
    expect(app.style.bottom).toBe('')
    expect(document.documentElement.style.getPropertyValue('--pomeloz-kb')).toBe('')
    expect(document.body.classList.contains('kb-open')).toBe(false)
  })
})
