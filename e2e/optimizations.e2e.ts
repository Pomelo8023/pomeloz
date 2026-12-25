import { test, expect } from '@playwright/test'

const json = (route: any, body: any) => route.fulfill({
  status: 200,
  contentType: 'application/json',
  body: JSON.stringify(body),
})

test.describe('本轮优化界面（真实浏览器）', () => {
  test('本对话放行支持三种粒度，可开关且显示对应标签', async ({ page }) => {
    const sent: any[] = []
    let scope: string | null = null
    await page.addInitScript(() => {
      localStorage.setItem('pomeloz-current-chat-id', 'task-perm')
    })
    await page.route(/\/api\/projects(\?.*)?$/, (route) => {
      if (route.request().method() === 'PUT') return json(route, { ok: true })
      return json(route, {
        projects: [{ id: 'p-pomelo', name: 'PomeloZ', path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', createdAt: 1, lastOpened: 1 }],
        current_project_id: 'p-pomelo',
      })
    })
    await page.route(/\/api\/approvals\/pending(\?.*)?$/, (route) => json(route, { approvals: [], count: 0 }))
    await page.route(/\/api\/approvals\/rules(\?.*)?$/, (route) => json(route, {
      rules: [], temp_allow: !!scope, temp_scope: scope || '',
    }))
    await page.route(/\/api\/approvals\/temp-allow$/, (route) => {
      const body = route.request().postDataJSON()
      sent.push(body)
      scope = body.enabled ? body.scope : null
      return json(route, { enabled: !!body.enabled, scope: scope || '', task_id: body.task_id })
    })
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/task-perm$/, (route) => json(route, {
      task: { id: 'task-perm', title: '权限测试', status: 'completed', project_path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', messages: [] },
    }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, {
      messages: [], start: 0, total: 0, has_more: false,
    }))
    await page.route(/\/api\/tasks\/[^/]+\/runtime$/, (route) => json(route, {
      task_id: 'task-perm', active: false, state: 'completed', status: 'completed',
      queued: false, pending_confirm: null, pending_question: null, stream: null,
    }))
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => { ws.onMessage(() => {}) })

    await page.goto('/')
    const chip = page.locator('.safety-chip')
    await expect(chip).toBeVisible()
    await chip.click()
    const menu = page.locator('.safety-menu')
    await expect(menu).toBeVisible()
    await expect(menu).toContainText('本对话仅允许改文件')
    await expect(menu).toContainText('本对话仅允许普通命令')
    await expect(menu).toContainText('本次对话全部允许')

    // 开启「仅允许改文件」：需要确认
    await menu.locator('.safety-option--temp', { hasText: '本对话仅允许改文件' }).click()
    await expect(page.locator('.cf-ok')).toBeVisible()
    await page.locator('.cf-ok').click()
    await expect.poll(() => sent.length).toBe(1)
    expect(sent[0]).toMatchObject({ task_id: 'task-perm', enabled: true, scope: 'file_ops' })
    await expect(chip).toContainText('本对话仅允许改文件')

    // 再点一次同一项 = 直接关闭，不再弹确认
    await chip.click()
    await menu.locator('.safety-option--temp', { hasText: '本对话仅允许改文件' }).click()
    await expect.poll(() => sent.length).toBe(2)
    expect(sent[1]).toMatchObject({ task_id: 'task-perm', enabled: false })
    await expect(chip).not.toContainText('本对话仅允许改文件')
  })

  test('运行详情显示模型路由/调用统计/任务回滚与复制诊断，回滚需确认', async ({ page }) => {
    let rolledBack = false
    let afterRollbackCheckpoints = false
    await page.addInitScript(() => {
      localStorage.setItem('pomeloz-current-chat-id', 'task-trace')
      localStorage.setItem('pomeloz-chat-messages-task-trace', JSON.stringify([
        { id: 'm2', role: 'assistant', content: '这是完成的回答', timestamp: Date.now() - 1000, status: 'done' },
      ]))
    })
    const routeInfo = {
      mode: 'hybrid', target: 'cloud',
      primary: { provider: 'agnes', model: 'agnes-3.0-flash' },
      fallbacks: [{ provider: 'glm', model: 'glm-4-flash' }],
      reason: '混合模式：归类为云端任务', fallback_used: false,
    }
    await page.route(/\/api\/projects(\?.*)?$/, (route) => {
      if (route.request().method() === 'PUT') return json(route, { ok: true })
      return json(route, {
        projects: [{ id: 'p-pomelo', name: 'PomeloZ', path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', createdAt: 1, lastOpened: 1 }],
        current_project_id: 'p-pomelo',
      })
    })
    await page.route(/\/api\/approvals\/pending(\?.*)?$/, (route) => json(route, { approvals: [], count: 0 }))
    await page.route(/\/api\/approvals\/rules(\?.*)?$/, (route) => json(route, { rules: [], temp_allow: false, temp_scope: '' }))
    await page.route(/\/api\/tasks(\?.*)?$/, (route) => json(route, { tasks: [] }))
    await page.route(/\/api\/tasks\/task-trace$/, (route) => json(route, {
      task: { id: 'task-trace', title: '运行详情测试', status: 'completed', project_path: 'C:/Users/Developer/Downloads/项目/项目/PomeloZ', messages: [] },
    }))
    await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, (route) => json(route, {
      messages: [
        { id: 'm1', role: 'user', content: '改一下文件', timestamp: Date.now() - 5000 },
        { id: 'm2', role: 'assistant', content: '这是完成的回答', timestamp: Date.now() - 1000, status: 'done' },
      ], start: 0, total: 2, has_more: false,
    }))
    await page.route(/\/api\/tasks\/task-trace\/runtime$/, (route) => json(route, {
      task_id: 'task-trace', active: false, state: 'completed', status: 'completed',
      queued: false, pending_confirm: null, pending_question: null, stream: null,
    }))
    await page.route(/\/api\/tasks\/task-trace\/trace$/, (route) => json(route, {
      summary: {
        tool_calls: 1, tool_time: 0.5, failed: 0, wall_time: 3.0,
        model_calls: 2, model_time: 2.1, model_failed: 0, model_fallbacks: 1,
        prompt_tokens: 200, completion_tokens: 40, total_tokens: 240,
      },
      entries: [
        { ts: 0.1, mark: 'model_route', detail: JSON.stringify(routeInfo) },
        { ts: 1.0, model_call: { round: 1, provider: 'agnes', model: 'agnes-3.0-flash', ok: true, elapsed: 1.2, fallback: false, total_tokens: 140 } },
        { ts: 1.5, model_call: { round: 2, provider: 'glm', model: 'glm-4-flash', ok: true, elapsed: 0.9, fallback: true, total_tokens: 100 } },
        { ts: 2.0, tool: 'read_file', ok: true, elapsed: 0.5, args: { path: 'src/app.py' } },
      ],
    }))
    await page.route(/\/api\/tasks\/task-trace\/checkpoints$/, (route) => {
      if (afterRollbackCheckpoints || rolledBack) {
        return json(route, {
          checkpoints: [],
          rollback: { available: false, count: 2, modified: 1, created: 1, skipped: 0, rolled_back_at: '2026-12-24 22:00:00' },
        })
      }
      return json(route, {
        checkpoints: [],
        rollback: { available: true, count: 2, modified: 1, created: 1, skipped: 0 },
      })
    })
    await page.route(/\/api\/tasks\/task-trace\/rollback$/, (route) => {
      rolledBack = true
      // 模拟回滚接口返回后，下一次刷新 checkpoints 已是回滚完成状态
      setTimeout(() => { afterRollbackCheckpoints = true }, 0)
      return json(route, { status: 'ok', restored: 1, deleted: 1, skipped: [], failed: [] })
    })
    await page.route(/\/api\/tasks\/task-trace\/diagnostics$/, (route) => json(route, {
      app: { name: 'PomeloZ', version: '0.1.0' }, task: { id: 'task-trace' }, trace_summary: { model_calls: 2 },
    }))
    await page.route(/\/api\/providers\/route(\?.*)?$/, (route) => json(route, routeBody(route)))

    function routeBody(_route: any) {
      return {
        mode: 'hybrid', target: 'cloud',
        primary: { provider: 'agnes', model: 'agnes-3.0-flash' },
        fallbacks: [{ provider: 'glm', model: 'glm-4-flash' }],
        reason: '混合模式：归类为云端任务', fallback_used: false,
      }
    }
    await page.routeWebSocket(/\/ws(\?|$)/, (ws) => { ws.onMessage(() => {}) })

    await page.goto('/')
    await expect(page.locator('.message__bubble--assistant').last()).toContainText('这是完成的回答')
    await page.locator('button[title="本题运行详情"]').first().click()

    const sheet = page.locator('.trace-sheet')
    await expect(sheet).toBeVisible()
    await expect(sheet).toContainText('模型路由')
    await expect(sheet).toContainText('agnes/agnes-3.0-flash')
    await expect(sheet).toContainText('降级顺序：glm/glm-4-flash')
    await expect(sheet).toContainText('模型调用 2 次')
    await expect(sheet).toContainText('240 tokens')
    await expect(sheet).toContainText('read_file')
    await expect(sheet).toContainText('任务级文件回滚')
    await expect(sheet.locator('.trace-rollback__btn')).toBeVisible()

    // 复制诊断按钮可用（不校验剪贴板内容，只验证接口被调用）
    let diagCalled = false
    await page.route(/\/api\/tasks\/task-trace\/diagnostics$/, (route) => {
      diagCalled = true
      return json(route, { app: { name: 'PomeloZ', version: '0.1.0' }, task: { id: 'task-trace' } })
    })
    await sheet.locator('.trace-copy').click()
    await expect.poll(() => diagCalled).toBe(true)

    // 任务级回滚需要确认
    await sheet.locator('.trace-rollback__btn').click()
    await expect(page.locator('.cf-ok')).toBeVisible()
    await page.locator('.cf-ok').click()
    await expect.poll(() => rolledBack).toBe(true)
    await expect(sheet).toContainText('本任务的文件改动已回滚')
  })
})