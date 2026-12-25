import { test, expect } from '@playwright/test'

const json = (route: any, body: any) => route.fulfill({
  status: 200,
  contentType: 'application/json',
  body: JSON.stringify(body),
})

test.describe('历史对话全局共享', () => {
  test('当前项目在 out_apk 时，历史抽屉仍显示所有项目对话；点开别的项目会自动切项目', async ({ page }) => {
    const nowSec = () => Math.floor(Date.now() / 1000)
    const projects = [
      { id: 'p-pomelo', name: 'PomeloZ', path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', createdAt: 1, lastOpened: 1 },
      { id: 'p-out', name: 'out_apk', path: 'C:/Users/Developer/Downloads/项目/apktool/out_apk', createdAt: 1, lastOpened: 2 },
      { id: 'p-you', name: '柚创', path: 'C:/Users/Developer/Downloads/项目/项目/柚创', createdAt: 1, lastOpened: 1 },
    ]
    let listQueries: string[] = []
    let savedProjects: any = null

    await page.route(/\/api\/projects(\?.*)?$/, async (route) => {
      if (route.request().method() === 'PUT') {
        savedProjects = route.request().postDataJSON()
        return json(route, { ok: true })
      }
      return json(route, { projects, current_project_id: 'p-out' })
    })
    await page.route(/\/api\/approvals\/pending(\?.*)?$/, (route) => json(route, { approvals: [], count: 0 }))
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => {
      listQueries.push(new URL(route.request().url()).search)
      return json(route, {
        tasks: [
          {
            id: 'task-out', title: 'out_apk 旧对话', status: 'completed',
            project_path: 'C:/Users/Developer/Downloads/项目/apktool/out_apk',
            created_at: nowSec() - 4000, updated_at: nowSec() - 3600,
          },
          {
            id: 'task-pomelo', title: 'PomeloZ 核心对话', status: 'completed',
            project_path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ',
            created_at: nowSec() - 1000, updated_at: nowSec() - 60,
          },
          {
            id: 'task-you', title: '柚创 设计对话', status: 'completed',
            project_path: 'C:/Users/Developer/Downloads/项目/项目/柚创',
            created_at: nowSec() - 8000, updated_at: nowSec() - 7200,
          },
          {
            id: 'task-eval', title: '评测任务不该出现', status: 'completed',
            project_path: 'C:/Users/Developer/PomeloZ_eval_copy2/eval_budget_ui',
            created_at: nowSec(), updated_at: nowSec(),
          },
        ],
      })
    })
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => {
      const url = route.request().url()
      const id = decodeURIComponent(url.split('/api/tasks/')[1].split('/')[0])
      if (id === 'task-pomelo') {
        return json(route, {
          messages: [
            { id: 'm1', role: 'user', content: 'PomeloZ 历史问题', timestamp: Date.now() - 5000 },
            { id: 'm2', role: 'assistant', content: '这是 PomeloZ 项目的回答', timestamp: Date.now() - 4000 },
          ],
          start: 0, total: 2, has_more: false,
        })
      }
      return json(route, { messages: [], start: 0, total: 0, has_more: false })
    })
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, {
      task_id: 'task-pomelo', active: false, state: 'completed', status: 'completed',
      queued: false, pending_confirm: null, pending_question: null, stream: null,
    }))
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      ws.onMessage(() => {})
    })

    await page.goto('/')
    await expect(page.locator('.chat-header__title')).toHaveText('out_apk')

    // 打开历史抽屉：不能只看 out_apk，所有项目的对话都应显示
    await page.locator('.chat-header__icon-btn').first().click()
    const drawer = page.locator('.drawer')
    await expect(drawer).toBeVisible()
    await expect(drawer).toContainText('out_apk 旧对话')
    await expect(drawer).toContainText('PomeloZ 核心对话')
    await expect(drawer).toContainText('柚创 设计对话')
    await expect(drawer).not.toContainText('评测任务不该出现')
    expect(listQueries.findIndex(q => q.includes('project_path'))).toBe(-1)

    // 点开 PomeloZ 项目的对话：自动切到 PomeloZ 项目并加载消息
    await drawer.locator('.chat-item', { hasText: 'PomeloZ 核心对话' }).click()
    await expect(page.locator('.chat-header__title')).toHaveText('PomeloZ')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('这是 PomeloZ 项目的回答')
    await expect.poll(() => savedProjects?.current_project_id, { timeout: 3000 }).toBe('p-pomelo')
  })

  test('刷新后恢复上次对话：自动同步到对话所属项目，不会把页头/追问留在别的项目', async ({ page }) => {
    let savedProjects: any = null
    await page.addInitScript(() => {
      localStorage.setItem('pomeloz-current-chat-id', 'task-pomelo')
      localStorage.setItem('pomeloz-chat-messages-task-pomelo', JSON.stringify([
        { id: 'm2', role: 'assistant', content: '这是 PomeloZ 项目的回答', timestamp: Date.now() - 1000, status: 'done' },
      ]))
    })
    await page.route(/\/api\/projects(\?.*)?$/, (route) => {
      if (route.request().method() === 'PUT') {
        savedProjects = route.request().postDataJSON()
        return json(route, { ok: true })
      }
      return json(route, {
        projects: [
          { id: 'p-pomelo', name: 'PomeloZ', path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', createdAt: 1, lastOpened: 1 },
          { id: 'p-out', name: 'out_apk', path: 'C:/Users/Developer/Downloads/项目/apktool/out_apk', createdAt: 1, lastOpened: 2 },
        ],
        current_project_id: 'p-out',
      })
    })
    await page.route(/\/api\/approvals\/pending(\?.*)?$/, (route) => json(route, { approvals: [], count: 0 }))
    await page.route(/\/api\/tasks\/task-pomelo$/, (route) => json(route, {
      task: {
        id: 'task-pomelo', title: 'PomeloZ 核心对话', status: 'completed',
        project_path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', messages: [],
      },
    }))
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, {
      messages: [
        { id: 'm1', role: 'user', content: 'PomeloZ 历史问题', timestamp: Date.now() - 5000 },
        { id: 'm2', role: 'assistant', content: '这是 PomeloZ 项目的回答', timestamp: Date.now() - 4000 },
      ],
      start: 0, total: 2, has_more: false,
    }))
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, {
      task_id: 'task-pomelo', active: false, state: 'completed', status: 'completed',
      queued: false, pending_confirm: null, pending_question: null, stream: null,
    }))
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => {
      ws.onMessage(() => {})
    })

    await page.goto('/')
    await expect(page.locator('.chat-header__title')).toHaveText('PomeloZ')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('这是 PomeloZ 项目的回答')
    await expect.poll(() => savedProjects?.current_project_id, { timeout: 3000 }).toBe('p-pomelo')
  })
})