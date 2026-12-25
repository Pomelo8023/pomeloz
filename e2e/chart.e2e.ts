import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import path from 'path'
import fs from 'fs'
import { mockUserMessageHttp } from './send'

/* 回归：架构图在手机竖屏（390×844）下的呈现
   - 手写 SVG（自带浅色底）：完整等比缩进容器，不横向溢出、不裁切
   - Mermaid（30+ 节点）：保持自然尺寸可横向滚动，而不是被压成一小团 */

const fixture = JSON.parse(
  fs.readFileSync(path.join(process.cwd(), 'e2e', 'fixtures', 'archDiagrams.json'), 'utf8'),
) as { svg: string; mermaid: string }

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

async function sendTwoDiagrams(page: Page) {
  const md = [
    'PomeloZ 整体架构图（已对齐真实文件）：',
    '',
    '```mermaid',
    fixture.mermaid,
    '```',
    '',
    '颜色版架构示意图：',
    '',
    '```svg',
    fixture.svg,
    '```',
  ].join('\n')

  await mockWs(page, (ws, msg) => {
    const taskId = msg?.task_id || 'e2e-chart-1'
    const steps: Record<string, any>[] = [
      { type: 'task_start', task_id: taskId },
      { type: 'message_start' },
      { type: 'message_chunk', round: 1, content: md, full_text: md },
      { type: 'tool_call', tool: 'final_answer', call_id: 'c1' },
      { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0.1, result: md },
      // 门禁放行后正式回答（和真实后端修复后的流一致）
      { type: 'message_chunk', round: 1, content: md, full_text: md },
      { type: 'task_end', task_id: taskId, status: 'completed' },
      { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
    ]
    steps.forEach((s) => send(ws, s))
  })

  await page.goto('/')
  await page.locator('.composer__input').fill('画架构图')
  await page.locator('.pill-send').click()
}

test.describe('图表容器（真实浏览器 · 手机竖屏）', () => {
  test('SVG 示意图完整显示、Mermaid 保持可读自然尺寸并可横向滚动', async ({ page }) => {
    await sendTwoDiagrams(page)

    // 两张图都渲染出来
    await expect(page.locator('.chart-wrapper')).toHaveCount(2, { timeout: 45000 })
    await expect(page.locator('.svg-container svg')).toHaveCount(1, { timeout: 15000 })
    await expect(page.locator('.mermaid-container svg')).toHaveCount(1, { timeout: 45000 })
    // 等 mermaid 动态加载完成（避免还在加载中测到占位）
    await page.waitForFunction(
      () => !!document.querySelector('.mermaid-container svg'),
      undefined,
      { timeout: 45000 },
    )

    // 1) 手写 SVG：不超出容器、不裁切、高度按比例
    const svgInfo = await page.evaluate(() => {
      const box = document.querySelector('.svg-container') as HTMLElement
      const svg = box.querySelector('svg') as SVGSVGElement
      const rb = box.getBoundingClientRect()
      const sb = svg.getBoundingClientRect()
      const vb = svg.viewBox?.baseVal
      return {
        boxW: rb.width,
        boxH: rb.height,
        svgW: sb.width,
        svgH: sb.height,
        scrollW: box.scrollWidth,
        clientW: box.clientWidth,
        vbRatio: vb && vb.height ? vb.width / vb.height : 0,
        svgRatio: sb.height ? sb.width / sb.height : 0,
      }
    })
    expect(svgInfo.svgW).toBeLessThanOrEqual(svgInfo.boxW + 1)
    // 横向没有溢出（以前 min-width:500px 会把两边切掉）
    expect(svgInfo.scrollW).toBeLessThanOrEqual(svgInfo.clientW + 1)
    // 宽高比与原图 viewBox 一致（等比缩放，没有被压扁/拉长）
    if (svgInfo.vbRatio > 0) {
      expect(Math.abs(svgInfo.svgRatio - svgInfo.vbRatio)).toBeLessThan(0.03)
    }
    // 顶部标题 / 底部 ~/.pomeloz 等内部元素都在 SVG 可视框内（高度不能被截断）
    const inner = await page.evaluate(() => {
      const svg = document.querySelector('.svg-container svg') as SVGSVGElement
      const r = svg.getBoundingClientRect()
      let minTop = Infinity
      let maxBottom = -Infinity
      svg.querySelectorAll('text, rect').forEach((el) => {
        const b = el.getBoundingClientRect()
        if (b.width === 0 && b.height === 0) return
        minTop = Math.min(minTop, b.top)
        maxBottom = Math.max(maxBottom, b.bottom)
      })
      return { top: r.top, bottom: r.bottom, height: r.height, minTop, maxBottom }
    })
    expect(inner.minTop).toBeGreaterThanOrEqual(inner.top - 1)
    expect(inner.maxBottom).toBeLessThanOrEqual(inner.bottom + 1)
    expect(inner.height).toBeGreaterThan(200)
    expect(await page.locator('.svg-container svg text').count()).toBeGreaterThan(10)

    // 2) 最终回答消息不能挂 is-intermediate 被整体压暗
    await expect(page.locator('.message__assistant.is-intermediate')).toHaveCount(0)

    // 3) Mermaid 大图：自然尺寸比容器宽 → 容器可横向滚动，图不再被缩成极小
    const mmdInfo = await page.evaluate(() => {
      const box = document.querySelector('.mermaid-container') as HTMLElement
      const svg = box.querySelector('svg') as SVGSVGElement
      const sb = svg.getBoundingClientRect()
      const rb = box.getBoundingClientRect()
      return {
        svgW: sb.width,
        svgH: sb.height,
        boxW: rb.width,
        scrollW: box.scrollWidth,
        clientW: box.clientWidth,
        fontPx: sb.width > 0 ? 14 : 0,
      }
    })
    expect(mmdInfo.svgW).toBeGreaterThan(mmdInfo.clientW + 20)
    expect(mmdInfo.scrollW).toBeGreaterThan(mmdInfo.clientW + 20)
    expect(mmdInfo.svgH).toBeGreaterThan(150)

    const out = path.join(process.cwd(), 'e2e-artifacts')
    fs.mkdirSync(out, { recursive: true })
    await page.locator('.message__bubble--assistant').last().scrollIntoViewIfNeeded()
    await page.screenshot({ path: path.join(out, 'chart-svg.png'), fullPage: false })
    await page.locator('.svg-container').scrollIntoViewIfNeeded()
    await page.locator('.svg-container').screenshot({ path: path.join(out, 'chart-svg-crop.png') })
  })
})