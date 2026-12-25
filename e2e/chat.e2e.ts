import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import path from 'path'
import { mockUserMessageHttp } from './send'

/* 用假 WS 回放事件流：前端以为连的是后端，实际由测试按剧本逐条下发 */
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

test.describe('PomeloZ 聊天页（真实浏览器）', () => {
  test('输入框：胶囊、+ 展开面板、不支持语音时不显示声波按钮', async ({ page }) => {
    // 模拟手机上的非安全上下文/不支持语音识别的浏览器（桌面 Chrome 自带 API，不能靠环境默认值）
    await page.addInitScript(() => {
      // @ts-ignore
      delete (window as any).webkitSpeechRecognition
      // @ts-ignore
      delete (window as any).SpeechRecognition
    })
    await page.goto('/')
    const pill = page.locator('.composer__pill')
    await expect(pill).toBeVisible()

    const ta = page.locator('.composer__input')
    await expect(ta).toBeVisible()
    // 不支持语音识别 → 语音按钮应隐藏、占位符退回「发消息…」
    await expect(page.locator('.pill-btn.voice-btn')).toHaveCount(0)
    await expect(ta).toHaveAttribute('placeholder', '发消息…')

    await page.locator('.pill-btn--more').click()
    await expect(page.locator('.composer-panel')).toBeVisible()
    await expect(page.locator('.composer-tile')).toHaveCount(3)
    await expect(page.locator('.composer-tile').nth(0)).toContainText('相机')
    await expect(page.locator('.composer-tile').nth(1)).toContainText('相册')
    await expect(page.locator('.composer-tile').nth(2)).toContainText('项目')
    await expect(page.locator('.composer-toggle')).toHaveCount(2)
    await expect(page.locator('.composer-note')).toContainText('内容由 AI 生成')

    // 再点一次收起
    await page.locator('.pill-btn--more').click()
    await expect(page.locator('.composer-panel')).toHaveCount(0)
  })

  test('修复后的正常流：单轮回答只出现一个气泡、一张完成卡片、无残留思考中', async ({ page }) => {
    await mockWs(page, (ws, msg) => {
      const taskId = msg?.task_id || 'e2e-ok-1'
      const steps: Record<string, any>[] = [
        { type: 'task_start', task_id: taskId },
        { type: 'message_start' },
        { type: 'message_chunk', round: 1, content: '我来画一张 SVG 示意图', full_text: '我来画一张 SVG 示意图' },
        { type: 'tool_call', tool: 'final_answer', args: { answer: '...' }, call_id: 'c1' },
        { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0.1, result: 'SVG 架构图如下' },
        // 门禁放行后，同一轮把答案正文补成最终回答（后端修复后的行为）
        { type: 'message_chunk', round: 1, content: 'SVG 架构图已经画好了，要点如下。', full_text: 'SVG 架构图已经画好了，要点如下。' },
        { type: 'task_end', task_id: taskId, status: 'completed' },
        { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
      ]
      steps.forEach((s) => send(ws, s))
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('svg')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message--assistant')).toHaveCount(1)
    await expect(page.locator('.message__bubble--assistant')).toContainText('SVG 架构图已经画好了')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    await expect(page.locator('.thinking-summary')).toHaveCount(0)
    // 只留一张「完成回答」，状态是完成
    await expect(page.locator('.tool-group')).toHaveCount(1)
    await expect(page.locator('.tool-group__status')).toHaveText('完成')
    await expect(page.locator('.scroll-bottom-btn')).toHaveCount(0)
  })

  test('兼容异常流：多轮重答 + 重复调用被拦 + 多张完成卡片也不乱', async ({ page }) => {
    await mockWs(page, (ws, msg) => {
      const taskId = msg?.task_id || 'e2e-multi-1'
      const steps: Record<string, any>[] = [
        { type: 'task_start', task_id: taskId },
        { type: 'message_start' },
        // 第 1 轮：旁白 + final_answer 被打回
        { type: 'message_chunk', round: 1, content: '我来画一张…', full_text: '我来画一张…' },
        { type: 'tool_call', tool: 'final_answer', call_id: 'c1' },
        { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0, result: '第一版' },
        // 第 2 轮：旁白被截断 + final_answer 被重复调用守卫拦截
        { type: 'message_chunk', round: 2, content: '我来重新交卷，把完', full_text: '我来重新交卷，把完' },
        { type: 'tool_call', tool: 'final_answer', call_id: 'c2' },
        { type: 'tool_result', tool: 'final_answer', call_id: 'c2', ok: false, elapsed: 0, result: '（连续两次调用结果相同，没有进展，这次调用已跳过）' },
        // 第 3 轮：正式回答
        { type: 'message_chunk', round: 3, content: 'SVG 架构图已经画好了。', full_text: 'SVG 架构图已经画好了。' },
        { type: 'task_end', task_id: taskId, status: 'completed' },
        { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
      ]
      steps.forEach((s) => send(ws, s))
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('svg')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message__bubble--assistant').last()).toContainText('SVG 架构图已经画好了')
    await expect(page.locator('.message__bubble--assistant').last()).not.toContainText('重新交卷')
    // 三段旁白都在，但只有最后一段不是 intermediate；中间两张被打回的卡片被隐藏
    await expect(page.locator('.message--assistant')).toHaveCount(3)
    await expect(page.locator('.message__assistant.is-intermediate')).toHaveCount(2)
    await expect(page.locator('.tool-group')).toHaveCount(0)
    // 没有残留的「思考中」，没有卡在「运行中」
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    await expect(page.locator('.thinking-summary')).toHaveCount(0)
    await expect(page.locator('.tool-group__status')).toHaveCount(0)
    // 一轮结束后不应还挂着 streaming 态（通过操作栏是否出现来验证）
    await expect(page.locator('.message__actions')).toHaveCount(1)

    const out = path.join(process.cwd(), 'e2e-artifacts')
    ;(await import('fs')).mkdirSync(out, { recursive: true })
    await page.screenshot({ path: path.join(out, 'stream-regression.png'), fullPage: false })
  })

  test('任务直接报错：空的思考占位气泡被收掉，显示失败卡片', async ({ page }) => {
    await mockWs(page, (ws, msg) => {
      const taskId = msg?.task_id || 'e2e-err-1'
      send(ws, { type: 'task_start', task_id: taskId })
      send(ws, { type: 'error', task_id: taskId, message: '模型调用失败，已重试 3 次' })
    })
    await page.goto('/')
    await page.locator('.composer__input').fill('测试报错')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message__error')).toBeVisible()
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    await expect(page.locator('.message--assistant')).toHaveCount(1)
  })
})