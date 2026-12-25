import { describe, it, expect } from 'vitest'
import { convertTaskMessages } from '@/utils/taskMessages'

describe('convertTaskMessages', () => {
  it('过滤 system 消息和空的工具调用占位 assistant', () => {
    const out = convertTaskMessages([
      { role: 'system', content: '你是助手' },
      { role: 'user', content: '你好' },
      { role: 'assistant', content: '', tool_calls: [{ id: 'c1', function: { name: 'read_file' } }] },
      { role: 'tool', tool_call_id: 'c1', content: '文件内容' },
    ])
    expect(out.map(m => m.role)).toEqual(['user', 'tool'])
  })

  it('把 pomeloz://uploads 引用换成可访问地址', () => {
    const out = convertTaskMessages([
      { role: 'user', content: '看图', images: ['pomeloz://uploads/a.png'] },
    ])
    expect(out[0].images).toEqual(['/api/uploads/a.png'])
  })

  it('工具消息挂上对应的工具名与参数', () => {
    const out = convertTaskMessages([
      {
        role: 'assistant',
        content: '',
        tool_calls: [{ id: 'c9', function: { name: 'run_command', arguments: '{"cmd":"ls"}' } }],
      },
      { role: 'tool', tool_call_id: 'c9', content: 'ok' },
    ])
    expect(out).toHaveLength(1)
    expect(out[0].toolName).toBe('run_command')
    expect(out[0].toolArgs).toEqual({ cmd: 'ls' })
    expect(out[0].toolStatus).toBe('success')
  })

  it('合并连续的 assistant 文字', () => {
    const out = convertTaskMessages([
      { role: 'assistant', content: '第一段。' },
      { role: 'assistant', content: '第二段。' },
    ])
    expect(out).toHaveLength(1)
    expect(out[0].content).toBe('第一段。第二段。')
  })

  it('取消时未闭合的 tool_call 补成已取消卡片，带正文的旁白保留', () => {
    const out = convertTaskMessages([
      { role: 'user', content: '全面检查' },
      {
        role: 'assistant',
        content: '我先检查之前找到的疑似 bug 区域。',
        tool_calls: [{ id: 'c1', function: { name: 'run_shell', arguments: '{"command":"pytest"}' } }],
        timestamp: 10,
      },
    ])
    expect(out.map(m => m.role)).toEqual(['user', 'assistant', 'tool'])
    expect(out[1].content).toBe('我先检查之前找到的疑似 bug 区域。')
    expect(out[2].toolName).toBe('run_shell')
    expect(out[2].toolArgs).toEqual({ command: 'pytest' })
    expect(out[2].toolStatus).toBe('cancelled')
    expect(out[2].toolCallId).toBe('c1')
  })

  it('历史工具状态按后端持久化的 ok/denied/cancelled 还原', () => {
    const out = convertTaskMessages([
      {
        role: 'assistant',
        content: '',
        tool_calls: [
          { id: 'a', function: { name: 'read_file', arguments: '{}' } },
          { id: 'b', function: { name: 'write_file', arguments: '{}' } },
          { id: 'c', function: { name: 'run_shell', arguments: '{}' } },
          { id: 'd', function: { name: 'read_file', arguments: '{}' } },
        ],
      },
      { role: 'tool', tool_call_id: 'a', content: 'ok', ok: true },
      { role: 'tool', tool_call_id: 'b', content: '拒绝写入', ok: false, denied: true },
      { role: 'tool', tool_call_id: 'c', content: '失败', ok: false },
      { role: 'tool', tool_call_id: 'd', content: '任务已取消，这次工具调用没有执行完。', ok: false, cancelled: true },
    ])
    expect(out.map(m => m.toolStatus)).toEqual(['success', 'denied', 'error', 'cancelled'])
  })

  it('老历史记录按结果前缀推断失败/拒绝状态', () => {
    const out = convertTaskMessages([
      {
        role: 'assistant',
        content: '',
        tool_calls: [
          { id: 'a', function: { name: 'run_shell', arguments: '{}' } },
          { id: 'b', function: { name: 'write_file', arguments: '{}' } },
        ],
      },
      { role: 'tool', tool_call_id: 'a', content: '错误: 参数错误' },
      { role: 'tool', tool_call_id: 'b', content: '拒绝写入：路径越界' },
    ])
    expect(out.map(m => m.toolStatus)).toEqual(['error', 'denied'])
  })

  it('错误 assistant 保持 error 状态，不与上一条普通回答合并', () => {
    const out = convertTaskMessages([
      { role: 'assistant', content: '我先查一下。' },
      { role: 'assistant', content: '模型调用失败', status: 'error' },
    ])
    expect(out).toHaveLength(2)
    expect(out[0].content).toBe('我先查一下。')
    expect(out[1].status).toBe('error')
    expect(out[1].content).toBe('模型调用失败')
  })
})
