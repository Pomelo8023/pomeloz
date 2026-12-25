import type { ChatMessage, TaskStatus } from '@/stores/chat'

/**
 * 前端 WebSocket 消息类型
 * 后端推送的事件会带 type 字段
 */
export type WsMessageType =
  | 'task_start'
  | 'message_start'
  | 'message_chunk'
  | 'message_end'
  | 'tool_call'
  | 'tool_result'
  | 'tool_confirm'
  | 'task_update'
  | 'error'
  | 'agent_finished'
  | 'status'
  | 'connected'
  | 'task_paused'
  | 'task_resumed'
  | 'task_cancelled'
  | 'pong'

export interface ToolConfirmPayload {
  toolName: string
  description: string
  toolArgs: Record<string, unknown>
}

export interface WsInboundMessage {
  type: WsMessageType | string
  // 各事件可能带的字段，用可选字段描述，避免 any
  task_id?: string
  seq?: string | number
  title?: string
  status?: string
  progress?: number
  current_step?: string
  content?: string
  tool?: string
  args?: Record<string, unknown>
  result?: string
  error?: boolean
  tool_name?: string
  description?: string
  tool_args?: Record<string, unknown>
  request_id?: string
  message?: string
  client_id?: string
  call_id?: string
  attempt?: number
  custom?: string
  delay?: number
  denied?: boolean
  edit_summary?: ChatMessage['editSummary']
  elapsed?: number
  file_path?: string
  from?: number
  max?: number
  ok?: boolean
  position?: number
  reason?: string
  refused?: boolean
  rule?: string
  rule_label?: string
  selected?: unknown[]
  skipped?: boolean
  to?: number
  question?: string
  header?: string
  options?: Array<string | Record<string, unknown>>
  multi_select?: boolean
  multiSelect?: boolean
  allow_custom?: boolean
  allowCustom?: boolean
  answered?: boolean
  expired?: boolean
  [key: string]: unknown
}

export interface WsOutboundMessage {
  type: string
  [key: string]: unknown
}

export interface ToolGroup {
  type: 'tool_group'
  tools: ChatMessage[]
  groupId: string
}

export interface MessageGroup {
  type: 'message'
  message: ChatMessage
}

export type GroupedMessage = ToolGroup | MessageGroup

/** 历史任务摘要（来自 /api/tasks 或侧边栏） */
export interface ChatTaskSummary {
  id: string
  title: string
  status?: TaskStatus | string
  progress?: number
  project_path?: string
  created_at?: number
  updated_at?: number
}
