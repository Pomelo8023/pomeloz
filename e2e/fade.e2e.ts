import { test, expect } from '@playwright/test'

/* 回归：顶栏/底栏边缘的渐隐模糊过渡（仿元宝）
   - 上下各有一层 pointer-events:none 的渐隐层，带 backdrop-filter blur + mask 渐变
   - 底部渐隐层上沿贴着输入区顶边，不会压住输入框
   - 消息区上下留白足够，滚到最顶/最底时首尾内容不被虚化吞掉 */
test('顶部和底部渐隐模糊过渡层生效且位置对齐', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('.chat-fade--top')).toHaveCount(1)
  await expect(page.locator('.chat-fade--bottom')).toHaveCount(1)

  const info = await page.evaluate(() => {
    const top = document.querySelector('.chat-fade--top') as HTMLElement
    const bot = document.querySelector('.chat-fade--bottom') as HTMLElement
    const footer = document.querySelector('.chat-input') as HTMLElement
    const msgs = document.querySelector('.chat-messages') as HTMLElement
    const ct = getComputedStyle(top)
    const cb = getComputedStyle(bot)
    const cm = getComputedStyle(msgs)
    return {
      topBackdrop: ct.backdropFilter || (ct as any).webkitBackdropFilter,
      topMask: ct.maskImage || (ct as any).webkitMaskImage,
      topPe: ct.pointerEvents,
      botBackdrop: cb.backdropFilter || (cb as any).webkitBackdropFilter,
      botMask: cb.maskImage || (cb as any).webkitMaskImage,
      botPe: cb.pointerEvents,
      botTop: bot.getBoundingClientRect().top,
      footerTop: footer.getBoundingClientRect().top,
      botHeight: bot.getBoundingClientRect().height,
      padTop: parseFloat(cm.paddingTop),
      padBottom: parseFloat(cm.paddingBottom),
      topHeight: top.getBoundingClientRect().height,
    }
  })

  expect(info.topBackdrop).toContain('blur(')
  expect(info.botBackdrop).toContain('blur(')
  expect(info.topMask).toContain('linear-gradient')
  expect(info.botMask).toContain('linear-gradient')
  expect(info.topPe).toBe('none')
  expect(info.botPe).toBe('none')
  // 底部渐隐层贴着输入区顶边（误差 ≤ 2px）
  expect(Math.abs((info.botTop + info.botHeight) - info.footerTop)).toBeLessThanOrEqual(2)
  // 上下留白分别不小于顶部/底部渐隐区伸入消息区的部分
  expect(info.padTop).toBeGreaterThanOrEqual(36)
  expect(info.padBottom).toBeGreaterThanOrEqual(info.botHeight)
})