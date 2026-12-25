import { test, expect, type Page } from '@playwright/test'
import { mockUserMessageHttp } from './send'

/* 可靠性回归：切后台断线、切历史对话、连续新建对话发起任务
   同样用假 WS 回放事件；任务快照接口 /tasks/:id/messages & /runtime 由测试按剧本提供。 */

const json = (route: any, body: any) => route.fulfill({
  status: 200,
  contentType: 'application/json',
  body: JSON.stringify(body),
})

/** 模拟手机切后台/回前台：改 document.visibilityState 并派发事件 */
async function setVisibility(page: Page, state: 'hidden' | 'visible') {
  await page.evaluate((s) => {
    const w = window as any
    if (!w.__e2eVisInstalled) {
      w.__e2eVisInstalled = true
      w.__e2eVis = document.visibilityState
      Object.defineProperty(document, 'visibilityState', {
        configurable: true,
        get: () => w.__e2eVis,
      })
    }
    w.__e2eVis = s
    document.dispatchEvent(new Event('visibilitychange'))
  }, state)
}

test.describe('PomeloZ 可靠性（多任务 / 断线 / 切对话）', () => {
  test('切后台断线再回来：任务不中断，回来看到完整回答', async ({ page }) => {
    let currentTaskId = ''
    let backendDone = false
    let connCount = 0
    let activeSocket: any = null
    let cancelReceived = false

    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      if (!backendDone || id !== currentTaskId) return json(route, { messages: [] })
      return json(route, {
        messages: [
          { id: 'u1', role: 'user', content: '开始长任务', timestamp: Date.now() - 2000 },
          { id: 'a1', role: 'assistant', content: '第一段内容，后台跑完了完整结果', timestamp: Date.now() },
        ],
        start: 0,
        total: 2,
        has_more: false,
      })
    })
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      const active = id === currentTaskId && !backendDone
      return json(route, {
        active,
        status: active ? 'running' : 'completed',
        queued: false,
        pending_confirm: null,
        stream: active ? { round: 1, full_text: '第一段内容' } : null,
      })
    })

    const onUserMessage = (ws: any, msg: any) => {
      currentTaskId = msg.task_id || 'task-bg'
      // 先流出一段，随后用户切后台、连接断开；任务在后台继续跑
      ws.send(JSON.stringify({ type: 'task_start', task_id: currentTaskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: currentTaskId }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: currentTaskId, round: 1,
        content: '第一段内容', full_text: '第一段内容',
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      connCount++
      activeSocket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'cancel') { cancelReceived = true; return }
        if (msg?.type === 'user_message') onUserMessage(ws, msg)
      })
    })
    await mockUserMessageHttp(page, () => activeSocket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('开始长任务')
    await page.locator('.pill-send').click()
    await expect(page.locator('.message__bubble--assistant')).toContainText('第一段内容')

    // 切后台 + 连接被系统断开；后台任务在这期间跑完
    await setVisibility(page, 'hidden')
    backendDone = true
    activeSocket?.close()
    await expect.poll(() => connCount, { timeout: 5000 }).toBeGreaterThanOrEqual(2)

    // 回到前台：快照校准补上完整回答
    await setVisibility(page, 'visible')
    await expect(page.locator('.message__bubble--assistant').last())
      .toContainText('第一段内容，后台跑完了完整结果')
    await expect(page.locator('.message__bubble--assistant').last())
      .not.toHaveText('第一段内容')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    expect(cancelReceived).toBe(false)
  })

  test('切换历史对话再回来：任务不被取消，回来继续接到最终回答', async ({ page }) => {
    let runningTaskId = ''
    let taskDone = false
    let activeSocket: any = null
    let cancelReceived = false

    const historyId = 'history-e2e-1'
    const nowSec = () => Math.floor(Date.now() / 1000)

    await page.route(/\/api\/tasks(\?.*)?$/, (route) => {
      const tasks: any[] = [
        { id: historyId, title: '历史对话', status: 'completed', updated_at: nowSec() - 3600 },
      ]
      if (runningTaskId) {
        tasks.unshift({
          id: runningTaskId,
          title: '正在跑的任务',
          status: taskDone ? 'completed' : 'running',
          updated_at: nowSec(),
        })
      }
      return json(route, { tasks })
    })
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      if (id === historyId) {
        return json(route, {
          messages: [
            { id: 'hu1', role: 'user', content: '历史问题', timestamp: Date.now() - 4000000 },
            { id: 'ha1', role: 'assistant', content: '这是历史对话的回答', timestamp: Date.now() - 3999000 },
          ],
          start: 0, total: 2, has_more: false,
        })
      }
      if (id === runningTaskId) {
        const msgs: any[] = [
          { id: 'ru1', role: 'user', content: '跑一个任务', timestamp: Date.now() - 1000 },
        ]
        if (taskDone) {
          msgs.push({
            id: 'ra1', role: 'assistant',
            content: '正在跑的任务第一段，第二段完成', timestamp: Date.now(),
          })
        }
        return json(route, { messages: msgs, start: 0, total: msgs.length, has_more: false })
      }
      return json(route, { messages: [], start: 0, total: 0, has_more: false })
    })
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      if (id === runningTaskId && !taskDone) {
        return json(route, {
          active: true,
          status: 'running',
          queued: false,
          pending_confirm: null,
          stream: { round: 1, full_text: '正在跑的任务第一段' },
        })
      }
      return json(route, { active: false, status: 'completed', queued: false, pending_confirm: null, stream: null })
    })

    const onUserMessage = (ws: any, msg: any) => {
      runningTaskId = msg.task_id || 'task-switch'
      activeSocket = ws
      ws.send(JSON.stringify({ type: 'task_start', task_id: runningTaskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: runningTaskId }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: runningTaskId, round: 1,
        content: '正在跑的任务第一段', full_text: '正在跑的任务第一段',
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      activeSocket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'cancel') { cancelReceived = true; return }
        if (msg?.type === 'user_message') onUserMessage(ws, msg)
      })
    })
    await mockUserMessageHttp(page, () => activeSocket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('跑一个任务')
    await page.locator('.pill-send').click()
    await expect(page.locator('.message__bubble--assistant')).toContainText('正在跑的任务第一段')

    // 打开历史抽屉，切到另一条历史对话
    await page.locator('.chat-header__icon-btn[title="消息记录"]').click()
    await page.locator('.chat-item', { hasText: '历史对话' }).click()
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('这是历史对话的回答')
    expect(cancelReceived).toBe(false)

    // 再切回仍在运行的那条对话：任务应还活着，流式内容恢复
    await page.locator('.chat-header__icon-btn[title="消息记录"]').click()
    await page.locator('.chat-item', { hasText: '正在跑的任务' }).click()
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('正在跑的任务第一段')
    expect(cancelReceived).toBe(false)

    // 后台任务继续产出并结束：当前对话接到最终回答
    taskDone = true
    activeSocket?.send(JSON.stringify({
      type: 'message_chunk', task_id: runningTaskId, round: 1,
      content: '，第二段完成', full_text: '正在跑的任务第一段，第二段完成',
    }))
    activeSocket?.send(JSON.stringify({
      type: 'task_update', task_id: runningTaskId, status: 'completed', progress: 100, current_step: '完成',
    }))
    await expect(page.locator('.message__bubble--assistant').last())
      .toContainText('正在跑的任务第一段，第二段完成')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    expect(cancelReceived).toBe(false)
  })

  test('新建对话再发任务：两条任务并行不互杀，旧任务事件不串台', async ({ page }) => {
    const taskIds: string[] = []
    const answers: Record<string, string> = {}
    let cancelReceived = false
    let socket: any = null

    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      const answer = answers[id]
      if (!answer) return json(route, { messages: [], start: 0, total: 0, has_more: false })
      const userText = id === taskIds[0] ? '任务一' : '任务二'
      return json(route, {
        messages: [
          { id: `${id}-u`, role: 'user', content: userText, timestamp: Date.now() - 1000 },
          { id: `${id}-a`, role: 'assistant', content: answer, timestamp: Date.now() },
        ],
        start: 0, total: 2, has_more: false,
      })
    })
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      return json(route, {
        active: false,
        status: 'completed',
        queued: false,
        pending_confirm: null,
        stream: null,
      })
    })

    const onUserMessage = (ws: any, msg: any) => {
        const id = msg.task_id
        taskIds.push(id)
        const first = taskIds.length === 1
        const text = first ? '任务一回答中' : '任务二回答完整'
        answers[id] = text
        // 两条任务都先保持“运行中”：后面的任务不再等前面的结束
        ws.send(JSON.stringify({ type: 'task_start', task_id: id }))
        ws.send(JSON.stringify({ type: 'message_start', task_id: id }))
        ws.send(JSON.stringify({
          type: 'message_chunk', task_id: id, round: 1, content: text, full_text: text,
        }))
      }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      socket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'cancel') { cancelReceived = true; return }
        if (msg?.type === 'user_message') onUserMessage(ws, msg)
      })
    })
    await mockUserMessageHttp(page, () => socket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('任务一')
    await page.locator('.pill-send').click()
    await expect(page.locator('.message__bubble--assistant')).toHaveCount(1)
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('任务一回答中')
    await expect.poll(() => taskIds.length).toBe(1)
    const firstId = taskIds[0]

    // 不取消任务一，直接新建对话
    await page.locator('.chat-header__icon-btn[title="消息记录"]').click()
    await page.locator('.new-chat-btn').click()
    await expect(page.locator('.message--user')).toHaveCount(0)
    expect(cancelReceived).toBe(false)

    // 发起任务二：新对话必须立刻拿到自己的回答，不被任务一占住
    await page.locator('.composer__input').fill('任务二')
    await page.locator('.pill-send').click()
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('任务二回答完整')
    await expect.poll(() => taskIds.length).toBe(2)
    const secondId = taskIds[1]
    expect(secondId).not.toBe(firstId)
    expect(cancelReceived).toBe(false)

    // 任务一的迟到事件不应改当前（任务二）视图
    socket?.send(JSON.stringify({
      type: 'message_chunk', task_id: firstId, round: 1,
      content: '旧任务迟到内容', full_text: '任务一回答中旧任务迟到内容',
    }))
    socket?.send(JSON.stringify({
      type: 'task_update', task_id: firstId, status: 'completed', progress: 100, current_step: '完成',
    }))
    socket?.send(JSON.stringify({ type: 'agent_finished', task_id: firstId, status: 'completed' }))
    await page.waitForTimeout(300)

    await expect(page.locator('.message__bubble--assistant')).toHaveCount(1)
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('任务二回答完整')
    await expect(page.locator('body')).not.toContainText('旧任务迟到内容')
    await expect(page.locator('.message__bubble--assistant').last()).not.toContainText('任务一回答中')

    // 任务二正常收尾
    socket?.send(JSON.stringify({
      type: 'task_update', task_id: secondId, status: 'completed', progress: 100, current_step: '完成',
    }))
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('任务二回答完整')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    expect(cancelReceived).toBe(false)
  })

  test('任务失败后终态校准：错误卡片不被旧快照里的长旁白冲掉', async ({ page }) => {
    const staleMessages = {
      messages: [
        { id: 'u1', role: 'user', content: '帮我修一下登录问题' },
        { id: 'a1', role: 'assistant', content: '我先查一下这个项目里的登录相关代码，再给你结论。' },
      ],
      start: 0,
      total: 2,
      has_more: false,
    }
    const idleRuntime = {
      active: false, state: 'failed', status: 'failed', queued: false,
      pending_confirm: null, pending_question: null, stream: null,
    }
    let errorSocket: any = null
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, staleMessages))
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, idleRuntime))
    const onUserMessage = (ws: any, msg: any) => {
      const taskId = msg.task_id || 'task-error'
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: taskId, round: 1,
        content: '我先查一下这个项目里的登录相关代码，再给你结论。',
        full_text: '我先查一下这个项目里的登录相关代码，再给你结论。',
      }))
      ws.send(JSON.stringify({
        type: 'error', task_id: taskId,
        message: '模型调用失败，已重试 3 次: timeout',
      }))
      ws.send(JSON.stringify({ type: 'agent_finished', task_id: taskId, status: 'failed' }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      errorSocket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') onUserMessage(ws, msg)
      })
    })
    await mockUserMessageHttp(page, () => errorSocket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('帮我修一下登录问题')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message__error')).toBeVisible()
    await expect(page.locator('.message__error')).toContainText('这条没跑通')
    // 留足快照校准时间：旧实现会用上面那条更长的旁白快照把错误卡片覆盖掉
    await page.waitForTimeout(500)
    await expect(page.locator('.message__error')).toBeVisible()
    await expect(page.locator('.message__error')).toContainText('这条没跑通')
    await expect(page.locator('.pill-send.streaming')).toHaveCount(0)
  })

  test('重进已取消的历史对话：未完成工具显示已取消，旁白不挂操作栏', async ({ page }) => {
    const cancelId = 'cancel-history-1'
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, {
      tasks: [{ id: cancelId, title: '已取消的检查', status: 'cancelled', updated_at: Math.floor(Date.now() / 1000) }],
    }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, {
      messages: [
        { id: 'u1', role: 'user', content: '全面检查', timestamp: Date.now() - 3000 },
        {
          id: 'a1', role: 'assistant', content: '我先检查之前找到的疑似 bug 区域。',
          tool_calls: [{ id: 'call-run', type: 'function', function: { name: 'run_shell', arguments: '{"command":"pytest"}' } }],
          timestamp: Date.now() - 2000,
        },
      ],
      start: 0, total: 2, has_more: false,
    }))
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, {
      active: false, state: 'cancelled', status: 'cancelled', queued: false,
      pending_confirm: null, pending_question: null, stream: null,
    }))
    await page.routeWebSocket(/\/ws(\?|$)/, () => {})

    await page.goto('/')
    await page.locator('.chat-header__icon-btn[title="消息记录"]').click()
    await page.locator('.chat-item', { hasText: '已取消的检查' }).click()

    await expect(page.locator('.message__assistant')).toContainText('我先检查之前找到的疑似 bug 区域。')
    await expect(page.locator('.tool-group__status')).toHaveText('已取消')
    await expect(page.locator('.message__assistant.is-intermediate')).toHaveCount(1)
    await expect(page.locator('.message__actions')).toHaveCount(0)
  })

  test('任务完成瞬间快照仍是旧运行态：最终答案不消失、不退回执行中', async ({ page }) => {
    const staleMessages = {
      messages: [
        { id: 'u1', role: 'user', content: '检查项目' },
        { id: 'a1', role: 'assistant', content: '我先检查之前找到的疑似 bug 区域。' },
      ],
      start: 0,
      total: 2,
      has_more: false,
    }
    const staleRuntime = {
      active: true,
      state: 'running',
      status: 'running',
      queued: false,
      pending_confirm: null,
      pending_question: null,
      stream: { round: 1, full_text: '我先检查之前找到的疑似 bug 区域。' },
    }
    let flashSocket: any = null
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, staleMessages))
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, staleRuntime))
    const onUserMessage = (ws: any, msg: any) => {
      const taskId = msg.task_id || 'task-flash'
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: taskId, round: 1,
        content: '我先检查之前找到的疑似 bug 区域。', full_text: '我先检查之前找到的疑似 bug 区域。',
      }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: taskId, round: 2,
        content: '最终答案：项目已经全部检查完毕，没有发现其他问题。',
        full_text: '最终答案：项目已经全部检查完毕，没有发现其他问题。',
      }))
      ws.send(JSON.stringify({
        type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成',
      }))
      ws.send(JSON.stringify({ type: 'agent_finished', task_id: taskId, status: 'completed' }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      flashSocket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') onUserMessage(ws, msg)
      })
    })
    await mockUserMessageHttp(page, () => flashSocket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('检查项目')
    await page.locator('.pill-send').click()

    await expect(page.locator('.message__bubble--assistant').last())
      .toContainText('最终答案：项目已经全部检查完毕')
    // 给快照校准留足往返时间：旧实现会在这段时间把答案替换成旧快照里的旁白
    await page.waitForTimeout(500)
    await expect(page.locator('.message__bubble--assistant').last())
      .toContainText('最终答案：项目已经全部检查完毕')
    await expect(page.locator('.message__bubble--assistant').last())
      .not.toContainText('我先检查之前')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    await expect(page.locator('.pill-send.streaming')).toHaveCount(0)
  })

  test('HTTP 发送失败可重试：同一条 message_id 自动重发且最终成功', async ({ page }) => {
    let failAll = true
    const postIds: string[] = []
    let activeSocket: any = null

    const onUserMessage = (ws: any, msg: any) => {
      const taskId = msg.task_id
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'message_chunk', task_id: taskId, round: 1,
        content: '重试成功后的回答', full_text: '重试成功后的回答',
      }))
      ws.send(JSON.stringify({
        type: 'task_update', task_id: taskId, status: 'completed', progress: 100, current_step: '完成',
      }))
      ws.send(JSON.stringify({ type: 'agent_finished', task_id: taskId, status: 'completed' }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      activeSocket = ws
    })
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, async (route) => {
      if (route.request().method() !== 'POST') {
        return route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"任务不存在"}' })
      }
      const body = route.request().postDataJSON?.() || {}
      postIds.push(body.message_id)
      if (failAll) {
        return route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"服务暂时不可用"}' })
      }
      const taskId = new URL(route.request().url()).pathname.split('/')[3]
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true, status: 'accepted', task_id: taskId, message_id: body.message_id }),
      })
      if (activeSocket) onUserMessage(activeSocket, { ...body, task_id: taskId })
    })

    await page.goto('/')
    await page.locator('.composer__input').fill('重试测试')
    await page.locator('.pill-send').click()

    // 3 次 HTTP 重试都失败后，消息变成可点击重试，占位气泡不能一直转圈
    await expect(page.locator('.message__send-retry')).toBeVisible({ timeout: 10000 })
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    await expect(page.locator('.pill-send.streaming')).toHaveCount(0)
    expect(postIds.length).toBe(3)
    expect(new Set(postIds).size).toBe(1)

    failAll = false
    await page.locator('.message__send-retry').click()
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('重试成功后的回答')
    expect(postIds.length).toBe(4)
    expect(new Set(postIds).size).toBe(1)
    await expect(page.locator('.message__send-retry')).toHaveCount(0)
  })
})