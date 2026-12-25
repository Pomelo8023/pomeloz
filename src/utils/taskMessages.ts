import type { ChatMessage } from '@/stores/chat'
import type { QuestionOption } from '@/types/question'
import type { ToolCallRecord } from '@/types/api'

/**
 * 后端任务消息 → 前端消息。
 * 之前这段逻辑长在 ChatView 里，翻页（加载更早）需要复用，所以抽出来。
 */

/** 后端持久化任务的原始消息（snake_case 字段与本地缓存字段混合） */
export interface RawTaskMessage {
  id?: string
  role?: string
  content?: unknown
  status?: string
  timestamp?: number
  tool_call_id?: string
  tool_calls?: ToolCallRecord[]
  edit_summary?: ChatMessage['editSummary']
  images?: string[]
  cancelled?: boolean
  denied?: boolean
  ok?: boolean
  [key: string]: unknown
}

export function normalizeToolArgs(args: unknown): Record<string, unknown> {
  if (typeof args === 'string') {
    try {
      return JSON.parse(args) as Record<string, unknown>
    } catch {
      return { raw: args }
    }
  }
  return (args || {}) as Record<string, unknown>
}

function normalizeQuestionOptions(raw: unknown): QuestionOption[] {
  if (!Array.isArray(raw)) return []
  const out: QuestionOption[] = []
  for (const item of raw) {
    if (typeof item === 'string') {
      const label = item.trim()
      if (label) out.push({ label })
    } else if (item && typeof item === 'object') {
      const rec = item as Record<string, unknown>
      const label = String(rec.label || rec.text || rec.value || '').trim()
      if (!label) continue
      const desc = String(rec.description || '').trim()
      out.push(desc ? { label, description: desc } : { label })
    }
  }
  return out
}

function toolResultToQuestion(m: RawTaskMessage, toolCall: { name: string; args: Record<string, unknown> } | undefined): ChatMessage | null {
  if (!toolCall || toolCall.name !== 'ask_user') return null
  const args = toolCall.args || {}
  const title = String(args.question || '').trim()
  const options = normalizeQuestionOptions(args.options)
  if (!title || !options.length) return null
  let result: Record<string, unknown> = {}
  if (typeof m.content === 'string') {
    try {
      const parsed: unknown = JSON.parse(m.content)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) result = parsed as Record<string, unknown>
    } catch { result = {} }
  } else if (m.content && typeof m.content === 'object' && !Array.isArray(m.content)) {
    result = m.content as Record<string, unknown>
  }
  const skipped = result.skipped === true
  const selected = skipped || !Array.isArray(result.selected)
    ? []
    : result.selected.map(x => String(x)).filter(Boolean)
  const custom = skipped || typeof result.custom !== 'string' ? '' : result.custom
  const answered = skipped || selected.length > 0 || custom.trim().length > 0
  return {
    id: `question-${m.tool_call_id || m.id || Math.random().toString(36).slice(2, 9)}`,
    role: 'question',
    content: title,
    status: 'done',
    timestamp: m.timestamp || Date.now(),
    question: {
      requestId: String(result.request_id || m.tool_call_id || m.id || ''),
      header: String(args.header || ''),
      question: title,
      options,
      multiSelect: !!args.multi_select,
      allowCustom: args.allow_custom !== false,
      answered,
      selected,
      custom,
      skipped,
      expired: !answered,
    },
  }
}

const TOOL_REFUSE_PREFIXES = ['拒绝写入', '拒绝', '已拒绝', '被拒绝']
const TOOL_FAIL_PREFIXES = ['错误', 'Error', 'ERROR', 'Traceback', '失败', '工具不存在', '参数错误', '未找到', '命令执行失败', '超时']

/** 历史工具消息的真实状态：优先读后端持久化的 ok/denied/cancelled，老数据按结果前缀推断 */
export function inferToolStatus(m: Partial<RawTaskMessage> | null | undefined): ChatMessage['toolStatus'] {
  if (m?.cancelled === true) return 'cancelled'
  if (m?.denied === true) return 'denied'
  if (m?.ok === false) return 'error'
  const text = typeof m?.content === 'string' ? m.content.trimStart() : ''
  if (TOOL_REFUSE_PREFIXES.some(p => text.startsWith(p))) return 'denied'
  if (TOOL_FAIL_PREFIXES.some(p => text.startsWith(p))) return 'error'
  return 'success'
}

export function convertTaskMessages(raw: RawTaskMessage[]): ChatMessage[] {
  const toolCallMap: Record<string, { name: string; args: Record<string, unknown> }> = {}
  const resolvedIds = new Set<string>()
  for (const m of raw) {
    if (m.role === 'tool') {
      const tid = m.tool_call_id || m.id || ''
      if (tid) resolvedIds.add(tid)
    }
    if (m.role === 'assistant' && m.tool_calls) {
      for (const tc of m.tool_calls) {
        const id = tc.id || tc.tool_call_id || ''
        if (id) {
          toolCallMap[id] = {
            name: tc.function?.name || tc.name || '',
            args: normalizeToolArgs(tc.function?.arguments ?? tc.args),
          }
        }
      }
    }
  }

  const mapped: ChatMessage[] = []
  let pendingSynthetic: ChatMessage[] = []
  const flushSynthetic = () => {
    if (pendingSynthetic.length) {
      mapped.push(...pendingSynthetic)
      pendingSynthetic = []
    }
  }

  for (const m of raw) {
    if (m.role === 'system') continue
    if (m.role === 'assistant' && m.tool_calls) {
      flushSynthetic()
      const unresolved: ChatMessage[] = []
      for (const tc of m.tool_calls) {
        const id = tc.id || tc.tool_call_id || ''
        if (!id || resolvedIds.has(id)) continue
        const tcInfo = toolCallMap[id]
        const name = tcInfo?.name || 'tool'
        unresolved.push({
          id: `cancelled-${id}`,
          role: 'tool',
          content: '',
          status: 'done',
          timestamp: m.timestamp || Date.now(),
          toolName: name,
          toolArgs: tcInfo?.args || {},
          toolResult: name === 'ask_user'
            ? '任务已取消，未完成这次提问。'
            : '任务已取消，这次工具调用没有执行完。',
          toolStatus: 'cancelled',
          toolElapsed: 0,
          toolCallId: id,
        })
      }
      if (m.content) {
        const base: ChatMessage = {
          id: m.id || Math.random().toString(36).slice(2, 11),
          role: 'assistant',
          content: typeof m.content === 'string' ? m.content : String(m.content),
          status: 'done',
          timestamp: m.timestamp || Date.now(),
          tool_calls: m.tool_calls,
        }
        if (m.edit_summary) base.editSummary = m.edit_summary
        mapped.push(base)
      }
      pendingSynthetic = unresolved
      continue
    }
    if (m.role !== 'tool') flushSynthetic()
    if (m.role === 'tool') {
      const tc = toolCallMap[m.tool_call_id || '']
      const questionCard = toolResultToQuestion(m, tc)
      if (questionCard) {
        mapped.push(questionCard)
        continue
      }
    }
    const role: ChatMessage['role'] =
      m.role === 'user' || m.role === 'assistant' || m.role === 'tool' || m.role === 'question' ? m.role : 'assistant'
    const base: ChatMessage = {
      id: m.id || Math.random().toString(36).slice(2, 11),
      role,
      content: typeof m.content === 'string' ? m.content : (m.content ? String(m.content) : ''),
      status: role === 'assistant' && m.status === 'error' ? 'error' : 'done',
      timestamp: m.timestamp || Date.now(),
      tool_calls: m.tool_calls,
      tool_call_id: m.tool_call_id,
    }
    if (role === 'assistant' && m.edit_summary) {
      base.editSummary = m.edit_summary
    }
    if (Array.isArray(m.images) && m.images.length) {
      base.images = m.images.map(r =>
        typeof r === 'string' && r.startsWith('pomeloz://uploads/')
          ? '/api/uploads/' + r.slice('pomeloz://uploads/'.length)
          : r
      )
    }
    if (role === 'tool') {
      const tc = toolCallMap[m.tool_call_id || '']
      base.toolName = tc?.name || 'tool'
      base.toolArgs = tc?.args || {}
      base.toolResult = typeof m.content === 'string' ? m.content : ''
      base.toolStatus = inferToolStatus(m)
      base.toolElapsed = 0
    }
    mapped.push(base)
  }
  flushSynthetic()

  const merged: ChatMessage[] = []
  for (const m of mapped) {
    const last = merged[merged.length - 1]
    if (
      m.role === 'assistant' &&
      last &&
      last.role === 'assistant' &&
      !last.tool_calls?.length &&
      !m.tool_calls?.length &&
      m.content &&
      last.status !== 'error' &&
      m.status !== 'error'
    ) {
      last.content = (last.content || '') + m.content
    } else {
      merged.push(m)
    }
  }
  return merged
}
