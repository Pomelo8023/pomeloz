import type { ChatMessage } from '@/stores/chat'

export interface ChunkEvent {
  content?: string
  full_text?: string
  round?: number
}

export type ChunkDecision =
  | { action: 'create'; content: string; round?: number }
  | { action: 'replace'; id: string; content: string; round?: number }
  | { action: 'append'; id: string; content: string }

/**
 * 决定一帧流式文本应该怎么落：新建一条、整段替换、还是追加。
 *
 * 两个坑都在这里兜住：
 * 1. 必须按「轮次」认领。手机走 relay，弱网或切后台会丢帧；
 *    只判断"最后一条是不是 streaming 的 assistant"的话，丢一帧就另起一条，
 *    屏幕上看就是"话说一半断了，下一句从头来"。
 * 2. 每帧都带 full_text（后端这一轮的全文），长度不小于当前内容时直接覆盖。
 *    顺序正常时等价于追加，丢过帧时一次性把缺的字补回来。
 */
export function planChunk(messages: ChatMessage[], ev: ChunkEvent): ChunkDecision {
  const text = typeof ev.content === 'string' ? ev.content : ''
  const full = typeof ev.full_text === 'string' ? ev.full_text : ''

  let target: ChatMessage | null = null
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    if (m.role === 'user') break // 不能跨过用户消息去认领上一条回答
    if (m.role !== 'assistant' || m.status !== 'streaming') continue
    // 发消息时前端会先放一条空的占位气泡（显示「思考中」），它还没有轮次编号。
    // 第一帧必须认领它，否则会另起一条，占位气泡就永远停在「思考中」。
    const isFreshPlaceholder = m.streamRound === undefined && !m.content
    if (ev.round === undefined || m.streamRound === ev.round || isFreshPlaceholder) {
      target = m
      break
    }
  }

  if (!target) {
    return { action: 'create', content: full || text, round: ev.round }
  }
  // 后端每一帧的 full_text 都是"这一轮到目前为止的全文"，是权威值：
  // 无条件用它覆盖，既能在丢帧后一次补齐，也不会因为长短判断失误把同一段拼两遍。
  // 只有老后端/别的后端不带 full_text 时，才退回按增量追加。
  if (full) {
    // 只有认领的是还没编号的占位气泡时才需要回传 round，让调用方把编号补上
    const needRound = target.streamRound === undefined && ev.round !== undefined
    return needRound
      ? { action: 'replace', id: target.id, content: full, round: ev.round }
      : { action: 'replace', id: target.id, content: full }
  }
  return { action: 'append', id: target.id, content: text }
}
