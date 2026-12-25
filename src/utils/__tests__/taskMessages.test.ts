import { describe, it, expect } from 'vitest'
import { convertTaskMessages } from '../taskMessages'

describe('convertTaskMessages ask_user 选项卡片', () => {
  it('把 ask_user 的 tool_call + tool_result 还原成可回放的选项卡片', () => {
    const raw = [
      { role: 'user', content: '我想吃水果' },
      {
        role: 'assistant',
        content: null,
        tool_calls: [{
          id: 'call-1',
          function: {
            name: 'ask_user',
            arguments: JSON.stringify({
              question: '你想吃哪种水果？',
              header: '选水果',
              options: [{ label: '苹果' }, { label: '梨子', description: '清甜' }],
              multi_select: false,
              allow_custom: true,
            }),
          },
        }],
      },
      {
        role: 'tool',
        tool_call_id: 'call-1',
        content: JSON.stringify({ request_id: 'q-1', selected: ['苹果'], custom: '', answer: '苹果' }),
      },
      { role: 'assistant', content: '给你推荐苹果。' },
    ]
    const msgs = convertTaskMessages(raw)
    const q = msgs.find(m => m.role === 'question')
    expect(q).toBeTruthy()
    expect(q!.question).toMatchObject({
      requestId: 'q-1',
      header: '选水果',
      question: '你想吃哪种水果？',
      multiSelect: false,
      allowCustom: true,
      answered: true,
      selected: ['苹果'],
      custom: '',
    })
    expect(q!.question!.options.map(o => o.label)).toEqual(['苹果', '梨子'])
    // ask_user 不再留下普通工具卡片
    expect(msgs.some(m => m.role === 'tool')).toBe(false)
    expect(msgs[msgs.length - 1].content).toBe('给你推荐苹果。')
  })

  it('支持多选 + 自定义答案', () => {
    const raw = [
      {
        role: 'assistant',
        content: null,
        tool_calls: [{
          id: 'call-2',
          function: {
            name: 'ask_user',
            arguments: JSON.stringify({
              question: '想吃什么？',
              options: [{ label: '苹果' }, { label: '梨子' }],
              multi_select: true,
            }),
          },
        }],
      },
      {
        role: 'tool',
        tool_call_id: 'call-2',
        content: JSON.stringify({ request_id: 'q-2', selected: ['苹果', '梨子'], custom: '香蕉' }),
      },
    ]
    const msgs = convertTaskMessages(raw)
    const q = msgs.find(m => m.role === 'question')
    expect(q!.question!.multiSelect).toBe(true)
    expect(q!.question!.selected).toEqual(['苹果', '梨子'])
    expect(q!.question!.custom).toBe('香蕉')
  })

  it('用户跳过时还原成已跳过的卡片', () => {
    const raw = [
      {
        role: 'assistant',
        content: null,
        tool_calls: [{
          id: 'call-3',
          function: {
            name: 'ask_user',
            arguments: JSON.stringify({
              question: '想吃什么？',
              options: [{ label: '苹果' }, { label: '梨子' }],
            }),
          },
        }],
      },
      {
        role: 'tool',
        tool_call_id: 'call-3',
        content: JSON.stringify({ request_id: 'q-3', selected: [], custom: '', skipped: true }),
      },
    ]
    const msgs = convertTaskMessages(raw)
    const q = msgs.find(m => m.role === 'question')
    expect(q!.question).toMatchObject({
      requestId: 'q-3',
      answered: true,
      skipped: true,
      expired: false,
    })
  })
})