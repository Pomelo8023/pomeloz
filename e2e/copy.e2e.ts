import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import { mockUserMessageHttp } from './send'

/* 回归：
   1) 图表顶栏「复制源码」必须复制原始 SVG / Mermaid 代码，不能是渲染后的文字或样式
   2) 旧版回答的「复制」按钮不能把末尾的「（本次改动记录：…）」一起复制出去 */

async function mockWs(page: Page, onUserMessage: (ws: WebSocketRoute, msg: any) => void) {
  const sockets: WebSocketRoute[] = []
  await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
    sockets.push(ws)
    ws.onMessage((raw) => {
      let msg: any = null
      try { msg = JSON.parse(raw.toString()) } catch { return }
      if (msg && msg.type === 'user_message') onUserMessage(ws, msg)
    })
  })
  await mockUserMessageHttp(page, () => sockets, onUserMessage)
}

const send = (ws: WebSocketRoute, ev: Record<string, any>) => ws.send(JSON.stringify(ev))

async function readClipboard(page: Page) {
  // Windows 系统剪贴板会把 \n 归一成 \r\n，比较按文本内容统一换行
  return page.evaluate(() => navigator.clipboard.readText()).then(t => t.replace(/\r\n/g, '\n'))
}

test.describe('复制源码与旧记录复制（真实浏览器 · 手机竖屏）', () => {
  test.beforeEach(async ({ context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  })

  test('图表顶栏「复制源码」复制的是 SVG / Mermaid 原始源码', async ({ page }) => {
    const mermaid = 'flowchart TB\n  A["开始"] --> B["结束"]'
    const svg = '<svg viewBox="0 0 120 60" xmlns="http://www.w3.org/2000/svg"><rect x="0" y="0" width="120" height="60" rx="8" fill="#fff"/><text x="60" y="34" text-anchor="middle" font-size="14" fill="#333">源图测试</text></svg>'
    const md = [
      '两张图：',
      '',
      '```mermaid',
      mermaid,
      '```',
      '',
      '```svg',
      svg,
      '```',
    ].join('\n')

    await mockWs(page, (ws, msg) => {
      const taskId = msg?.task_id || 'e2e-copy-chart'
      const steps: Record<string, any>[] = [
        { type: 'task_start', task_id: taskId },
        { type: 'message_start' },
        { type: 'message_chunk', round: 1, content: md, full_text: md },
        { type: 'tool_call', tool: 'final_answer', call_id: 'c1' },
        { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0.1, result: md },
        { type: 'message_chunk', round: 1, content: md, full_text: md },
        { type: 'task_end', task_id: taskId, status: 'completed' },
        { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
      ]
      steps.forEach((s) => send(ws, s))
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('画图')
    await page.locator('.pill-send').click()

    await expect(page.locator('.chart-wrapper')).toHaveCount(2, { timeout: 45000 })
    await page.waitForFunction(() => !!document.querySelector('.mermaid-container svg'), undefined, { timeout: 45000 })

    const copyButtons = page.locator('.chart-toolbar__btn[data-act="copy"]')
    await expect(copyButtons).toHaveCount(2)

    // 第 1 张是 Mermaid
    await copyButtons.nth(0).scrollIntoViewIfNeeded()
    await copyButtons.nth(0).click()
    await expect.poll(() => readClipboard(page)).toBe(mermaid)

    // 第 2 张是 SVG
    await copyButtons.nth(1).scrollIntoViewIfNeeded()
    await copyButtons.nth(1).click()
    await expect.poll(() => readClipboard(page)).toBe(svg)
  })

  test('旧版回答复制时不再带上「本次改动记录」文字', async ({ page }) => {
    const answer = '下面是整体架构图。'
    const legacyContent = answer + '\n\n（本次改动记录：\n本次任务没有改文件。）'

    await mockWs(page, (ws, msg) => {
      const taskId = msg?.task_id || 'e2e-copy-legacy'
      const steps: Record<string, any>[] = [
        { type: 'task_start', task_id: taskId },
        { type: 'message_start' },
        { type: 'message_chunk', round: 1, content: legacyContent, full_text: legacyContent },
        { type: 'tool_call', tool: 'final_answer', call_id: 'c1' },
        { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0.1, result: legacyContent },
        { type: 'message_chunk', round: 1, content: legacyContent, full_text: legacyContent },
        { type: 'task_end', task_id: taskId, status: 'completed' },
        { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
      ]
      steps.forEach((s) => send(ws, s))
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('旧回答')
    await page.locator('.pill-send').click()

    const bubble = page.locator('.message__bubble--assistant').last()
    await expect(bubble).toContainText('下面是整体架构图。')
    await expect(bubble).not.toContainText('本次改动记录')
    await expect(page.locator('.change-card')).toHaveCount(1)

    const copyBtn = page.locator('.message__actions .action-btn[title="复制"]').last()
    await copyBtn.scrollIntoViewIfNeeded()
    await copyBtn.click()
    await expect.poll(() => readClipboard(page)).toBe(answer)
  })
})