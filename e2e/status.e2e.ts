import { test, expect, type Page, type WebSocketRoute } from '@playwright/test'
import { mockUserMessageHttp } from './send'

/* 回归：
   1) 流式对话结束后，「完成回答」卡片应排在最终回答上面，5 个操作按钮在最终回答最底部（与重进会话一致）
   2) 本次改动记录不再是一段文字，而是可展开的小状态框（改了文件 / 没改文件两种状态） */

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

async function runTask(page: Page, editSummary: any, answer: string, legacyRecordText = '') {
  await mockWs(page, (ws, msg) => {

    const taskId = msg?.task_id || 'e2e-status-1'
    const steps: Record<string, any>[] = [
      { type: 'task_start', task_id: taskId },
      { type: 'message_start' },
      { type: 'message_chunk', round: 1, content: answer, full_text: answer },
      { type: 'tool_call', tool: 'final_answer', call_id: 'c1' },
      { type: 'tool_result', tool: 'final_answer', call_id: 'c1', ok: true, elapsed: 0.1, result: legacyRecordText || answer },
      { type: 'message_chunk', round: 1, content: answer, full_text: answer, edit_summary: editSummary },
      { type: 'task_end', task_id: taskId, status: 'completed' },
      { type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成' },
    ]
    steps.forEach((s) => send(ws, s))
  })

  await page.goto('/')
  await page.locator('.composer__input').fill('改一下这个文件')
  await page.locator('.pill-send').click()
  await expect(page.locator('.change-card')).toHaveCount(1)
}

test.describe('改动状态框 & 消息底部顺序（真实浏览器 · 手机竖屏）', () => {
  test('修改了文件：状态框显示文件数/增删行，点开看文件明细；完成卡片在回答上面', async ({ page }) => {
    await runTask(page, {
      changed: true,
      total_edits: 1,
      changed_lines: 15,
      files: [
        { path: 'src/utils/demo.ts', added: 12, removed: 3, existed: true },
        { path: 'src/utils/new-file.ts', added: 20, removed: 0, existed: false },
      ],
      blocked: [],
    }, '已经改好了，并跑过检查。')

    // 正文不应该混入「本次改动记录」文字
    await expect(page.locator('.message__bubble--assistant').last()).not.toContainText('本次改动记录')

    const card = page.locator('.change-card')
    await expect(card).toContainText('修改了 2 个文件')
    await expect(card).toContainText('+32')
    await expect(card).toContainText('-3')
    // 收起时不显示文件明细
    await expect(card.locator('.change-card__body')).toHaveCount(0)
    // 点开展开明细
    await card.locator('.change-card__head').click()
    await expect(card.locator('.change-card__body')).toBeVisible()
    await expect(card).toContainText('src/utils/demo.ts')
    await expect(card).toContainText('src/utils/new-file.ts')
    await expect(card).toContainText('新建')

    // 顺序：工具卡片（完成回答）在最终回答上面；5 个操作按钮在回答底部
    const order = await page.evaluate(() => {
      const tool = document.querySelector('.tool-group') as HTMLElement | null
      const assistant = document.querySelectorAll('.message__assistant')
      const last = assistant[assistant.length - 1] as HTMLElement | null
      const actions = document.querySelector('.message__actions') as HTMLElement | null
      if (!tool || !last || !actions) return null
      return {
        toolTop: tool.getBoundingClientRect().top,
        assistantTop: last.getBoundingClientRect().top,
        actionsTop: actions.getBoundingClientRect().top,
        cardTop: (document.querySelector('.change-card') as HTMLElement).getBoundingClientRect().top,
        inLastAssistant: last.contains(actions),
      }
    })
    expect(order).not.toBeNull()
    expect(order!.toolTop).toBeLessThan(order!.assistantTop)
    expect(order!.inLastAssistant).toBe(true)
    expect(order!.actionsTop).toBeGreaterThan(order!.cardTop)
  })

  test('任务在工具执行中「终止」：旁白不挂操作栏，运行中的工具收尾为已取消', async ({ page }) => {
    let sock: WebSocketRoute | null = null
    await mockWs(page, (ws, msg) => {
      sock = ws
      const taskId = msg?.task_id || 'e2e-cancel-1'
      send(ws, { type: 'task_start', task_id: taskId })
      send(ws, { type: 'message_start' })
      send(ws, { type: 'message_chunk', round: 1, content: '我先检查之前找到的疑似 bug 区域。', full_text: '我先检查之前找到的疑似 bug 区域。' })
      send(ws, { type: 'tool_call', tool: 'read_file', call_id: 'c1', args: { path: 'a.py' } })
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('全面检查')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message__assistant')).toContainText('我先检查之前找到的疑似 bug 区域。')
    await expect(page.locator('.tool-group')).toHaveCount(1)
    // 运行中：旁白是中间旁白，不显示 5 个操作按钮
    await expect(page.locator('.message__assistant.is-intermediate')).toHaveCount(1)
    await expect(page.locator('.message__actions')).toHaveCount(0)

    // 点底部停止按钮终止任务
    await page.locator('.pill-send.streaming').click()
    await expect(page.locator('.message__actions')).toHaveCount(0)
    await expect(page.locator('.tool-group__status')).toHaveText('已取消')
    // 后端迟到的取消回执也不能把布局改回去
    sock && send(sock, { type: 'task_cancelled', task_id: 'e2e-cancel-1' })
    await expect(page.locator('.message__actions')).toHaveCount(0)
    await expect(page.locator('.tool-group__status')).toHaveText('已取消')
  })

  test('没有改文件：状态框显示「未修改文件」，点开说明本次没有改动任何文件', async ({ page }) => {
    await runTask(page, {
      changed: false,
      total_edits: 0,
      changed_lines: 0,
      files: [],
      blocked: [],
    }, '下面是整体架构图。')

    const card = page.locator('.change-card')
    await expect(card).toContainText('未修改文件')
    await card.locator('.change-card__head').click()
    await expect(card.locator('.change-card__body')).toContainText('没有创建、修改或删除任何文件')
  })
})