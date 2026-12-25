import type { ChatMessage } from '@/stores/chat'

export type MessageGroup =
  | {
      type: 'message'
      message: ChatMessage
      hide?: boolean
      /** 后面紧跟着工具调用的"中间旁白"，不该挂操作栏 */
      intermediate?: boolean
    }
  | {
      type: 'tool_group'
      tools: ChatMessage[]
      groupId?: string
      /** 中间过程里被门禁打回的「完成回答」卡片：后面还有正式回答时隐藏 */
      hide?: boolean
    }

/** 这一组是不是"被后面正式回答取代的 final_answer 卡片" */
function isSupersededFinalAnswer(tools: ChatMessage[], msgs: ChatMessage[], nextIndex: number): boolean {
  if (!tools.length || !tools.every(t => t.toolName === 'final_answer')) return false
  for (let i = nextIndex; i < msgs.length; i++) {
    const m = msgs[i]
    if (m.role === 'user') break
    if (m.role === 'assistant' && (m.content || '').trim()) return true
  }
  return false
}

/**
 * 把扁平的 messages 合成"文字段 + 工具组"的展示序列。
 * 纯函数，方便单测，也顺手把 2200 行的 ChatView 减了点肥。
 */
export function groupMessages(msgs: ChatMessage[]): MessageGroup[] {
  const groups: MessageGroup[] = []
  let currentToolGroup: ChatMessage[] = []

  for (let i = 0; i < msgs.length; i++) {
    const msg = msgs[i]
    if (msg.role === 'tool') {
      currentToolGroup.push(msg)
      continue
    }
    if (currentToolGroup.length > 0) {
      groups.push({
        type: 'tool_group',
        tools: [...currentToolGroup],
        groupId: currentToolGroup[0].id,
        hide: isSupersededFinalAnswer(currentToolGroup, msgs, i),
      })
      currentToolGroup = []
    }
    const next = msgs[i + 1]
    // 只有「后面还有正式回答」，或后面只是 final_answer 收尾卡片时，当前这条才不能当旁白。
    // 反过来说：后面紧跟普通工具（读文件/执行命令…）且这一轮到此为止（比如刚点了取消），
    // 它就是过程旁白，不能算最终回答，否则 5 个操作按钮会跑到工具卡片上方。
    let hasLaterAssistant = false
    const nextTools: ChatMessage[] = []
    if (msg.role === 'assistant' && next && next.role === 'tool') {
      let j = i + 1
      while (j < msgs.length && msgs[j].role === 'tool') {
        nextTools.push(msgs[j])
        j++
      }
      for (; j < msgs.length; j++) {
        const m = msgs[j]
        if (m.role === 'user') break
        if (m.role === 'assistant' && (m.content || '').trim()) { hasLaterAssistant = true; break }
      }
    }
    const nextIsFinalOnly = nextTools.length > 0 && nextTools.every(t => t.toolName === 'final_answer')
    // 带 tool_calls 的 assistant 本来就是发起工具调用前的旁白；即使历史里缺了工具卡片，
    // 也不能把它当成最终回答（否则终止/异常任务的操作栏又会跑到半截过程下面）。
    const hasToolCalls = Array.isArray((msg as { tool_calls?: unknown[] }).tool_calls) && ((msg as { tool_calls?: unknown[] }).tool_calls?.length || 0) > 0
    const isIntermediate = msg.role === 'assistant' && (
      hasToolCalls || (nextTools.length > 0 && (
        hasLaterAssistant || msg.status === 'streaming' || !nextIsFinalOnly
      ))
    )
    groups.push({ type: 'message', message: msg, hide: false, intermediate: isIntermediate })
  }

  if (currentToolGroup.length > 0) {
    groups.push({
      type: 'tool_group',
      tools: [...currentToolGroup],
      groupId: currentToolGroup[0].id,
    })
  }

  // 流式对话里，「最终回答」气泡经常是先建好的占位气泡，位置排在最后一张
  // final_answer 卡片前面；重进会话读取后端存档时顺序却是「卡片 → 回答」。
  // 这里统一成后一种顺序，避免 5 个操作按钮实时在卡片上面、重进又跑到下面。
  const ordered: MessageGroup[] = []
  for (let i = 0; i < groups.length; i++) {
    const g = groups[i]
    const next = groups[i + 1]
    if (
      g.type === 'message' &&
      g.message.role === 'assistant' &&
      !g.intermediate &&
      (g.message.content || '').trim() &&
      next &&
      next.type === 'tool_group' &&
      !next.hide &&
      next.tools.length > 0 &&
      next.tools.every(t => t.toolName === 'final_answer')
    ) {
      ordered.push(next, g)
      i++
      continue
    }
    ordered.push(g)
  }
  return ordered
}
