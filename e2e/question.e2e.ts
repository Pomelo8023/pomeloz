import { test, expect } from '@playwright/test'
import { mockUserMessageHttp } from './send'

test.describe('ask_user 选择弹窗', () => {
  test('单选：弹窗点选项立即发送，关闭后聊天只留轻量记录', async ({ page }) => {
    let taskId = ''
    let answer: any = null
    let socket: any = null

    const onUserMessage = (ws: any, msg: any) => {
      taskId = msg.task_id
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'user_question',
        task_id: taskId,
        request_id: 'q-e2e-1',
        header: '选水果',
        question: '你想吃哪种水果？',
        options: [
          { label: '苹果', description: '脆甜，适合直接吃' },
          { label: '梨子', description: '清甜多汁' },
          { label: '西瓜' },
        ],
        multi_select: false,
        allow_custom: true,
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      socket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') {
          onUserMessage(ws, msg)
        } else if (msg?.type === 'user_question_answer') {
          answer = msg
          ws.send(JSON.stringify({
            type: 'user_question_answered', task_id: taskId,
            request_id: msg.request_id, selected: msg.selected, custom: msg.custom,
          }))
          ws.send(JSON.stringify({
            type: 'message_chunk', task_id: taskId, round: 2,
            content: '好的，给你推荐苹果。', full_text: '好的，给你推荐苹果。',
          }))
          ws.send(JSON.stringify({
            type: 'task_update', task_id: taskId, status: 'completed',
            progress: 100, current_step: '完成',
          }))
        }
      })
    })
    await mockUserMessageHttp(page, () => socket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('我想吃水果')
    await page.locator('.pill-send').click()

    const overlay = page.locator('.question-overlay')
    await expect(overlay).toBeVisible()
    const card = overlay.locator('.question-card')
    await expect(card).toBeVisible()
    await expect(card).toContainText('你想吃哪种水果？')
    await expect(card.locator('.question-option')).toHaveCount(3)
    // 弹窗是模态的：不插在聊天记录里，点遮罩也不会误关
    await expect(page.locator('.message__question')).toHaveCount(0)
    await overlay.click({ position: { x: 5, y: 5 } })
    await expect(overlay).toBeVisible()
    // 选项卡片出来时不该还留着「思考中」占位
    await expect(page.locator('.message__thinking')).toHaveCount(0)

    await card.locator('.question-option', { hasText: '苹果' }).click()
    await expect.poll(() => answer).not.toBeNull()
    expect(answer).toMatchObject({
      type: 'user_question_answer',
      task_id: taskId,
      request_id: 'q-e2e-1',
      selected: ['苹果'],
      custom: '',
    })
    await expect(overlay).toHaveCount(0)
    await expect(page.locator('.question-card')).toHaveCount(0)
    await expect(page.locator('.message__question-record')).toContainText('已选择：苹果')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('好的，给你推荐苹果。')
    await expect(page.locator('.message__thinking')).toHaveCount(0)
    expect(socket).toBeTruthy()
  })

  test('多选需确认；自定义填写可用', async ({ page }) => {
    let taskId = ''
    const answers: any[] = []
    let socket: any = null

    const onUserMessage = (ws: any, msg: any) => {
      taskId = msg.task_id
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'user_question',
        task_id: taskId,
        request_id: 'q-e2e-multi',
        header: '多选',
        question: '你想吃哪些水果？',
        options: [{ label: '苹果' }, { label: '梨子' }, { label: '西瓜' }],
        multi_select: true,
        allow_custom: true,
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      socket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') {
          onUserMessage(ws, msg)
        } else if (msg?.type === 'user_question_answer') {
          answers.push(msg)
          ws.send(JSON.stringify({
            type: 'user_question_answered', task_id: taskId,
            request_id: msg.request_id, selected: msg.selected, custom: msg.custom,
          }))
          if (msg.request_id === 'q-e2e-multi') {
            ws.send(JSON.stringify({
              type: 'user_question',
              task_id: taskId,
              request_id: 'q-e2e-custom',
              header: '补充',
              question: '还有别的偏好吗？',
              options: [{ label: '没有' }, { label: '有' }],
              multi_select: false,
              allow_custom: true,
            }))
          } else {
            ws.send(JSON.stringify({
              type: 'message_chunk', task_id: taskId, round: 2,
              content: '好的，已经记下了。', full_text: '好的，已经记下了。',
            }))
            ws.send(JSON.stringify({
              type: 'task_update', task_id: taskId, status: 'completed',
              progress: 100, current_step: '完成',
            }))
          }
        }
      })
    })
    await mockUserMessageHttp(page, () => socket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('我想买点水果')
    await page.locator('.pill-send').click()

    const overlay = page.locator('.question-overlay')
    const firstCard = overlay.locator('.question-card')
    await expect(firstCard).toBeVisible()
    // 多选点选项不立即发送，要按确认
    await firstCard.locator('.question-option', { hasText: '苹果' }).click()
    await firstCard.locator('.question-option', { hasText: '梨子' }).click()
    expect(answers.length).toBe(0)
    await firstCard.locator('.question-confirm').click()
    await expect.poll(() => answers.length).toBe(1)
    expect(answers[0]).toMatchObject({
      request_id: 'q-e2e-multi',
      selected: ['苹果', '梨子'],
      custom: '',
    })
    await expect(page.locator('.message__question-record').first()).toContainText('已选择：苹果、梨子')

    // 弹窗更新为第二问：只填自定义，不选预设选项
    const secondCard = overlay.locator('.question-card')
    await expect(secondCard).toContainText('还有别的偏好吗？')
    await secondCard.locator('.question-custom-input').fill('香蕉')
    await secondCard.locator('.question-custom-send').click()
    await expect.poll(() => answers.length).toBe(2)
    expect(answers[1]).toMatchObject({
      request_id: 'q-e2e-custom',
      selected: [],
      custom: '香蕉',
    })
    await expect(overlay).toHaveCount(0)
    await expect(page.locator('.question-card')).toHaveCount(0)
    await expect(page.locator('.message__question-record').nth(1)).toContainText('自定义回答：香蕉')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('好的，已经记下了。')
    await expect(page.locator('.message__question-record')).toHaveCount(2)
  })

  test('弹窗内自定义填写可直接回答当前问题，不会另起任务', async ({ page }) => {
    let taskId = ''
    let answer: any = null
    const userMessages: any[] = []
    let socket: any = null

    const onUserMessage = (ws: any, msg: any) => {
      userMessages.push(msg)
      taskId = msg.task_id
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'user_question',
        task_id: taskId,
        request_id: 'q-e2e-composer',
        header: '选水果',
        question: '你想吃哪种水果？',
        options: [{ label: '苹果' }, { label: '梨子' }],
        multi_select: false,
        allow_custom: true,
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      socket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') {
          onUserMessage(ws, msg)
        } else if (msg?.type === 'user_question_answer') {
          answer = msg
          ws.send(JSON.stringify({
            type: 'user_question_answered', task_id: taskId,
            request_id: msg.request_id, selected: msg.selected, custom: msg.custom,
          }))
          ws.send(JSON.stringify({
            type: 'message_chunk', task_id: taskId, round: 2,
            content: '好的，那就吃葡萄。', full_text: '好的，那就吃葡萄。',
          }))
          ws.send(JSON.stringify({
            type: 'task_update', task_id: taskId, status: 'completed',
            progress: 100, current_step: '完成',
          }))
        }
      })
    })
    await mockUserMessageHttp(page, () => socket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('我想吃水果')
    await page.locator('.pill-send').click()

    const overlay = page.locator('.question-overlay')
    const card = overlay.locator('.question-card')
    await expect(card).toBeVisible()
    await card.locator('.question-custom-input').fill('葡萄')
    await card.locator('.question-custom-send').click()

    await expect.poll(() => answer).not.toBeNull()
    expect(answer).toMatchObject({
      type: 'user_question_answer',
      task_id: taskId,
      request_id: 'q-e2e-composer',
      selected: [],
      custom: '葡萄',
    })
    expect(userMessages.length).toBe(1)
    await expect(overlay).toHaveCount(0)
    await expect(page.locator('.message__question-record')).toContainText('自定义回答：葡萄')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('好的，那就吃葡萄。')
  })

  test('等待选项的任务计入待处理角标，会话列表显示「等你选择」', async ({ page }) => {
    const now = Math.floor(Date.now() / 1000)
    await page.route(/\/api\/approvals\/pending(\?.*)?$/, (route) => {
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          approvals: [{
            kind: 'question',
            task_id: 'q-badge-task',
            tool_name: 'ask_user',
            description: '你想吃哪种水果？',
            request_id: 'q-badge',
            waited_seconds: 5,
          }],
          count: 1,
        }),
      })
    })
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => {
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          tasks: [{
            id: 'q-badge-task',
            title: '选个水果',
            created_at: now,
            updated_at: now,
            project_path: '',
            status: 'running',
          }],
        }),
      })
    })

    await page.goto('/')
    await expect(page.locator('.chat-header__badge')).toHaveText('1')
    await page.locator('.chat-header__icon-btn').first().click()
    const drawer = page.locator('.drawer')
    await expect(drawer).toBeVisible()
    await expect(drawer).toContainText('待我处理')
    await expect(drawer.locator('.chat-item__badge')).toHaveText('等你选择')
  })

  test('跳过按钮：发送 skipped，弹窗关闭并留已跳过记录后继续回答', async ({ page }) => {
    let taskId = ''
    let answer: any = null
    let socket: any = null

    const onUserMessage = (ws: any, msg: any) => {
      taskId = msg.task_id
      ws.send(JSON.stringify({ type: 'task_start', task_id: taskId }))
      ws.send(JSON.stringify({ type: 'message_start', task_id: taskId }))
      ws.send(JSON.stringify({
        type: 'user_question',
        task_id: taskId,
        request_id: 'q-e2e-skip',
        question: '你想吃哪种水果？',
        options: [{ label: '苹果' }, { label: '梨子' }],
        multi_select: false,
        allow_custom: true,
      }))
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      socket = ws
      ws.onMessage((raw) => {
        let msg: any = null
        try { msg = JSON.parse(raw.toString()) } catch { return }
        if (msg?.type === 'user_message') {
          onUserMessage(ws, msg)
        } else if (msg?.type === 'user_question_answer') {
          answer = msg
          ws.send(JSON.stringify({
            type: 'user_question_answered', task_id: taskId,
            request_id: msg.request_id, selected: msg.selected, custom: msg.custom,
            skipped: !!msg.skipped,
          }))
          ws.send(JSON.stringify({
            type: 'message_chunk', task_id: taskId, round: 2,
            content: '那我帮你选最稳妥的苹果。', full_text: '那我帮你选最稳妥的苹果。',
          }))
          ws.send(JSON.stringify({
            type: 'task_update', task_id: taskId, status: 'completed',
            progress: 100, current_step: '完成',
          }))
        }
      })
    })
    await mockUserMessageHttp(page, () => socket, onUserMessage)

    await page.goto('/')
    await page.locator('.composer__input').fill('我想吃水果')
    await page.locator('.pill-send').click()

    const overlay = page.locator('.question-overlay')
    const card = overlay.locator('.question-card')
    await expect(card).toBeVisible()
    await card.locator('.question-skip').click()

    await expect.poll(() => answer).not.toBeNull()
    expect(answer).toMatchObject({
      type: 'user_question_answer',
      task_id: taskId,
      request_id: 'q-e2e-skip',
      selected: [],
      custom: '',
      skipped: true,
    })
    await expect(overlay).toHaveCount(0)
    await expect(page.locator('.question-card')).toHaveCount(0)
    await expect(page.locator('.message__question-record')).toContainText('已跳过，由 AI 自己决定')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('那我帮你选最稳妥的苹果。')
  })
})