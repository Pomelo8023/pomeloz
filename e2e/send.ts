import type { Page, Route, WebSocketRoute } from '@playwright/test'

/**
 * 前端现在通过 HTTP POST /api/tasks/:id/messages 发送用户消息。
 * E2E 用假 WS 回放剧本时，把 POST 当作“已接收”并转发给原有的 onUserMessage 剧本函数，
 * 这样不用改每个用例的流式事件脚本。
 */
export async function mockUserMessageHttp(
  page: Page,
  getSocket: () => WebSocketRoute | WebSocketRoute[] | null | undefined,
  onUserMessage: (ws: any, msg: any) => void,
) {
  await page.route(/\/api\/tasks\/[^/]+\/messages(\?.*)?$/, async (route: Route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const body = route.request().postDataJSON?.() || {}
    const pathname = new URL(route.request().url()).pathname
    const taskId = decodeURIComponent(pathname.split('/')[3] || body.task_id || '')
    const msg = { ...body, task_id: taskId }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ok: true,
        status: 'accepted',
        task_id: taskId,
        message_id: body.message_id || '',
      }),
    })
    const sockets = getSocket()
    if (Array.isArray(sockets)) {
      sockets.forEach((ws) => onUserMessage(ws, msg))
    } else if (sockets) {
      onUserMessage(sockets, msg)
    }
  })
}