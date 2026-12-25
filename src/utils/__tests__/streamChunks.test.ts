import { describe, it, expect } from 'vitest'
import { planChunk } from '../streamChunks'
import type { ChatMessage } from '@/stores/chat'

function msg(over: Partial<ChatMessage>): ChatMessage {
  return {
    id: over.id || Math.random().toString(36).slice(2),
    role: 'assistant',
    content: '',
    timestamp: 0,
    status: 'streaming',
    ...over,
  } as ChatMessage
}

describe('planChunk / 流式帧归属', () => {
  it('没有可接的消息时新建一条', () => {
    const plan = planChunk([msg({ role: 'user', content: '帮我看看', status: 'done' })], {
      content: '我注意到 ', full_text: '我注意到 ', round: 1,
    })
    expect(plan.action).toBe('create')
    expect(plan.action === 'create' && plan.content).toBe('我注意到 ')
    expect(plan.action === 'create' && plan.round).toBe(1)
  })

  it('同轮次 + streaming 时覆盖（等价追加）', () => {
    const m = msg({ id: 'a1', content: '我注意到 ChatView ', streamRound: 1 })
    const plan = planChunk([m], {
      content: '里有个 88KB', full_text: '我注意到 ChatView 里有个 88KB', round: 1,
    })
    expect(plan).toEqual({ action: 'replace', id: 'a1', content: '我注意到 ChatView 里有个 88KB' })
  })

  it('丢过帧也能自愈：中间缺的字一次补齐', () => {
    // 前端只收到前后两段，中间 atView.vue 那截丢了
    const m = msg({ id: 'a1', content: '我注意到 88KB 的 Ch', streamRound: 7 })
    const plan = planChunk([m], {
      content: '文件和对应的 56KB',
      full_text: '我注意到 88KB 的 ChatView.vue 文件和对应的 56KB',
      round: 7,
    })
    expect(plan.action).toBe('replace')
    expect(plan.action === 'replace' && plan.content).toContain('ChatView.vue')
  })

  it('不同轮次不粘在一起，另起一条', () => {
    const m = msg({ id: 'a1', content: '第一轮的结论', streamRound: 2 })
    const plan = planChunk([m], {
      content: '第二轮开头', full_text: '第二轮开头', round: 3,
    })
    expect(plan.action).toBe('create')
  })

  it('不跨过用户消息去认领上一条回答', () => {
    const messages = [
      msg({ id: 'a1', content: '上一轮的话', streamRound: 2 }),
      msg({ id: 'u1', role: 'user', content: '新问题', status: 'done' }),
    ]
    const plan = planChunk(messages, { content: '新一轮', full_text: '新一轮', round: 4 })
    expect(plan.action).toBe('create')
  })

  it('没有 round 字段（老后端）时按旧的"最近一条 streaming"处理', () => {
    const m = msg({ id: 'a1', content: '半句' })
    const plan = planChunk([m], { content: '话', full_text: '半句话' })
    expect(plan).toEqual({ action: 'replace', id: 'a1', content: '半句话' })
  })

  it('发消息时预放的「思考中」空占位气泡会被第一帧认领，不会另起一条', () => {
    const placeholder = msg({ id: 'ph', content: '', status: 'streaming' })
    const plan = planChunk([msg({ role: 'user', content: 'svg', status: 'done' }), placeholder], {
      content: '我来画一张', full_text: '我来画一张', round: 1,
    })
    expect(plan).toEqual({ action: 'replace', id: 'ph', content: '我来画一张', round: 1 })
  })

  it('下一轮不会被上一轮的空占位气泡抢走（已有轮次编号就不再算占位）', () => {
    const prev = msg({ id: 'a1', content: '第一轮', status: 'streaming', streamRound: 1 })
    const ph = msg({ id: 'ph2', content: '', status: 'streaming' })
    const plan = planChunk([prev, ph], {
      content: '第二轮', full_text: '第二轮', round: 2,
    })
    expect(plan).toEqual({ action: 'replace', id: 'ph2', content: '第二轮', round: 2 })
  })

  it('没有 full_text 的增量帧才按追加处理', () => {
    const m = msg({ id: 'a1', content: '前半句', streamRound: 1 })
    const plan = planChunk([m], { content: '后半句', round: 1 })
    expect(plan).toEqual({ action: 'append', id: 'a1', content: '后半句' })
  })

  it('full_text 比本地短也以全文为准（不把同一段拼两遍）', () => {
    const m = msg({ id: 'a1', content: '已经收到的比较长的一段', streamRound: 1 })
    const plan = planChunk([m], { content: '尾', full_text: '短的', round: 1 })
    expect(plan).toEqual({ action: 'replace', id: 'a1', content: '短的' })
  })
})
