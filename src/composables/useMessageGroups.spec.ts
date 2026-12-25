import { describe, it, expect } from 'vitest'
import { groupMessages } from '@/composables/useMessageGroups'
import type { ChatMessage } from '@/stores/chat'

const m = (id: string, role: ChatMessage['role'], extra: Partial<ChatMessage> = {}) => ({
  id,
  role,
  content: id,
  timestamp: 1,
  ...extra,
}) as ChatMessage

describe('groupMessages', () => {
  it('相邻工具消息合成一个工具组', () => {
    const groups = groupMessages([m('u1', 'user'), m('t1', 'tool'), m('t2', 'tool'), m('a1', 'assistant')])
    expect(groups.map(g => g.type)).toEqual(['message', 'tool_group', 'message'])
    const tg = groups[1]
    expect(tg.type === 'tool_group' && tg.tools?.length).toBe(2)
  })

  it('工具组在消息之间切换时被切断', () => {
    const groups = groupMessages([m('t1', 'tool'), m('a1', 'assistant'), m('t2', 'tool')])
    expect(groups.map(g => g.type)).toEqual(['tool_group', 'message', 'tool_group'])
  })

  it('后面紧跟工具且仍在流式执行的 assistant 标记为中间旁白（不挂操作栏）', () => {
    const groups = groupMessages([m('a1', 'assistant', { status: 'streaming' }), m('t1', 'tool')])
    const first = groups[0]
    expect(first.type === 'message' && first.intermediate).toBe(true)
  })

  it('一轮结束后的最终回答即使后面跟着 final_answer 工具组，也不再压暗，且工具组排在回答前', () => {
    const groups = groupMessages([
      m('a1', 'assistant', { status: 'done' }),
      m('t1', 'tool', { toolName: 'final_answer' }),
    ])
    expect(groups.map(g => g.type)).toEqual(['tool_group', 'message'])
    const msg = groups[1]
    expect(msg.type === 'message' && msg.message.id === 'a1' && msg.intermediate).toBe(false)
  })

  it('中间旁白后面还有正式回答时仍标记为中间旁白', () => {
    const groups = groupMessages([
      m('a1', 'assistant', { status: 'done' }),
      m('t1', 'tool'),
      m('a2', 'assistant', { content: '正式回答', status: 'done' }),
    ])
    const first = groups[0]
    expect(first.type === 'message' && first.intermediate).toBe(true)
    expect(groups[2].type === 'message' && groups[2].intermediate).toBe(false)
  })

  it('任务在工具执行中途被取消/终止：工具前的旁白仍算中间旁白，操作栏不会跑到工具卡片上方', () => {
    const groups = groupMessages([
      m('u1', 'user', { content: '全面检查' }),
      m('a1', 'assistant', { content: '我先检查之前找到的疑似 bug 区域。', status: 'done' }),
      m('t1', 'tool', { toolName: 'read_file', toolStatus: 'cancelled' }),
    ])
    expect(groups.map(g => g.type)).toEqual(['message', 'message', 'tool_group'])
    const msg = groups[1]
    expect(msg.type === 'message' && msg.intermediate).toBe(true)
  })

  it('历史里带 tool_calls 的旁白即使缺了工具卡片也不算最终回答', () => {
    const groups = groupMessages([
      m('u1', 'user', { content: '全面检查' }),
      m('a1', 'assistant', {
        content: '我先检查一下。',
        status: 'done',
        tool_calls: [{ id: 'c1', function: { name: 'read_file' } }],
      }),
    ])
    const msg = groups[1]
    expect(msg.type === 'message' && msg.intermediate).toBe(true)
  })

  it('后面还有正式回答时，中间的「完成回答」卡片隐藏', () => {
    const groups = groupMessages([
      m('a1', 'assistant'),
      m('t1', 'tool', { toolName: 'final_answer' }),
      m('a2', 'assistant', { content: '正式回答' }),
    ])
    const tg = groups.find(g => g.type === 'tool_group')
    expect(tg && tg.type === 'tool_group' && tg.hide).toBe(true)
  })

  it('末尾的「完成回答」卡片保留显示', () => {
    const groups = groupMessages([
      m('a1', 'assistant'),
      m('t1', 'tool', { toolName: 'final_answer' }),
    ])
    const tg = groups.find(g => g.type === 'tool_group')
    expect(tg && tg.type === 'tool_group' && !tg.hide).toBe(true)
  })

  it('空消息返回空分组', () => {
    expect(groupMessages([])).toEqual([])
  })
})
