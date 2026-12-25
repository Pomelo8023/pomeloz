import { defineStore } from 'pinia'
import { ref, computed, watch } from 'vue'

const STORAGE_PREFIX = 'pomeloz-chat-messages-'
const DEFAULT_CHAT_KEY = 'pomeloz-chat-messages-default'
const CURRENT_CHAT_KEY = 'pomeloz-current-chat-id'

function getStorageKey(chatId: string | null): string {
  return chatId ? STORAGE_PREFIX + chatId : DEFAULT_CHAT_KEY
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant' | 'system' | 'tool' | 'question'
  content: string
  timestamp: number
  toolName?: string
  toolResult?: string
  toolStatus?: 'running' | 'success' | 'error' | 'denied' | 'cancelled'
  status?: 'pending' | 'streaming' | 'done' | 'error'
  /** 用户消息 HTTP 发送状态：发送中 / 已确认 / 发送失败可重试 */
  sendStatus?: 'sending' | 'sent' | 'failed'
  /** 用户消息的客户端唯一编号，用于 HTTP 重试幂等 */
  messageId?: string
  thinking?: string
  thinkingStartedAt?: number
  toolArgs?: Record<string, unknown>
  toolCallId?: string
  toolFilePath?: string
  images?: string[]            // 用户消息带的图片（data URL 或 /api/uploads/xxx）
  toolElapsed?: number          // 工具执行耗时（毫秒）
  thinkingEndAt?: number        // 思考结束时间，用于算"思考了 N 秒"
  tool_calls?: import('@/types/api').ToolCallRecord[]
  tool_call_id?: string
  rating?: 'up' | 'down' | null
  createdAt?: number
  /** 这条回答属于后端的第几轮输出（流式帧乱序/丢帧时用来认领，别把两段话粘一起） */
  streamRound?: number
  /** 临时状态条（"连接中断，2 秒后重试…"这类）：始终只保留一条，任务结束即移除 */
  transient?: boolean
  /** 本次任务的改动记录（后端结构化数据，渲染成可展开状态框） */
  editSummary?: import('@/utils/changeRecord').EditSummary | null
  /** ask_user 选项卡片数据（role === 'question' 时使用） */
  question?: import('@/types/question').QuestionPayload
}

export type TaskStatus =
  | 'queued'
  | 'running'
  | 'paused'
  | 'awaiting_confirmation'
  | 'awaiting_question'
  | 'completed'
  | 'failed'
  | 'cancelled'

export interface TaskState {
  id: string
  title: string
  status: TaskStatus
  progress: number
  currentStep: string
  startTime: number
}

// 从 localStorage 加载指定对话的消息
const PAGE_SIZE = 100

function loadMessagesFromStorage(chatId: string | null = null): ChatMessage[] {
  try {
    const key = getStorageKey(chatId)
    const saved = localStorage.getItem(key)
    if (saved) {
      const msgs = JSON.parse(saved)
      const cleaned = msgs
        .map((m: ChatMessage) => {
          if (m.status === 'streaming') {
            return { ...m, status: 'done' as const }
          }
          // 刷新/关闭页面时还没确认送达的用户消息，重开后显示为可重试，不永远停在“发送中”
          if (m.sendStatus === 'sending') {
            return { ...m, sendStatus: 'failed' as const }
          }
          return m
        })
        .filter((m: ChatMessage) => {
          if (m.role === 'assistant' && (!m.content || m.content.trim() === '')) {
            return false
          }
          // 过滤掉后端自动注入的"停止调查"提示（不应该显示给用户）
          if (m.role === 'user' && m.content && m.content.includes('你已经做了足够的调查')) {
            return false
          }
          return true
        })
      // 只加载最后50条，往上滑再加载更早的
      return cleaned.slice(-PAGE_SIZE)
    }
  } catch (e) {
    console.error('加载聊天消息失败:', e)
  }
  return []
}

// 从 localStorage 加载当前对话 ID
function loadCurrentChatId(): string | null {
  try {
    return localStorage.getItem(CURRENT_CHAT_KEY)
  } catch {
    return null
  }
}

export const useChatStore = defineStore('chat', () => {
  const currentChatId = ref<string | null>(loadCurrentChatId())
  const messages = ref<ChatMessage[]>(loadMessagesFromStorage(currentChatId.value))
  const currentTask = ref<TaskState | null>(null)
  const isConnected = ref(false)
  const isStreaming = ref(false)
  const inputText = ref('')

  const messageCount = computed(() => messages.value.length)

  // 后端分页状态：historyStart 是"当前内存里第一条消息在后端消息数组里的下标"
  const historyStart = ref(0)
  const hasMoreHistory = ref(false)
  const loadingHistory = ref(false)
  const historyTotal = ref(0)

  // 保存指定对话的消息到 localStorage
  function saveMessagesToStorage(chatId: string | null = currentChatId.value) {
    try {
      const key = getStorageKey(chatId)
      // 保存时不保存 streaming 状态的消息，避免刷新后显示异常
      // 图片也不进 localStorage：一张截图 base64 就 200KB+，几张就顶满 5MB 配额，
      // 会连带把文字历史一起写失败。刷新后从后端任务里重新拉图片地址即可。
      const toSave = messages.value.map(m => {
        const base = m.status === 'streaming' ? { ...m, status: 'done' as const } : { ...m }
        if (base.images && base.images.some(s => s.startsWith('data:'))) {
          delete base.images
        }
        return base
      })
      try {
        localStorage.setItem(key, JSON.stringify(toSave))
      } catch (e) {
        // localStorage 超限（长对话超 5MB）时，保留最近 100 条消息防止数据丢失
        console.warn('聊天记录超出本地存储上限，截断旧消息:', e)
        const trimmed = toSave.slice(-PAGE_SIZE)
        localStorage.setItem(key, JSON.stringify(trimmed))
      }
    } catch (e) {
      console.error('保存聊天消息失败:', e)
    }
  }

  // 消息变化时自动保存到 localStorage（防抖）
  let saveTimer: ReturnType<typeof setTimeout> | null = null
  // 跳过加载标志位：保留给需要"只改 id 不加载"的场景
  let pendingSaveId: string | null = currentChatId.value
  watch(messages, () => {
    // 捕获"当前这条消息属于哪个对话"，避免切换对话的瞬间把旧消息写进新对话的键
    pendingSaveId = currentChatId.value
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = setTimeout(() => saveMessagesToStorage(pendingSaveId), 300)
  }, { deep: true })

  // 当前对话 ID 变化时只记录 id，不再用 localStorage 覆盖内存里的消息
  // （历史消息的加载统一走 loadMessagesForChat，避免两份数据源打架）
  watch(currentChatId, (newId) => {
    try {
      if (newId) {
        localStorage.setItem(CURRENT_CHAT_KEY, newId)
      } else {
        localStorage.removeItem(CURRENT_CHAT_KEY)
      }
    } catch (e) {
      console.error('保存当前对话 ID 失败:', e)
    }
  })

  // 加载指定对话的消息（用于从后端加载历史消息后切换）
  function loadEarlier(): number {
    // 从localStorage加载更早的消息
    try {
      const key = getStorageKey(currentChatId.value)
      const saved = localStorage.getItem(key)
      if (saved) {
        const all = JSON.parse(saved)
        const currentlyLoaded = messages.value.length
        if (currentlyLoaded >= all.length) return 0
        const start = Math.max(0, all.length - currentlyLoaded - PAGE_SIZE)
        const earlier = all.slice(start, all.length - currentlyLoaded)
        messages.value = [...earlier, ...messages.value]
        return earlier.length
      }
    } catch (e) {
      console.error('加载更早消息失败:', e)
    }
    return 0
  }

  /** 打开一个对话时用：整体替换消息，并记录后端分页位置 */
  function loadMessagesForChat(
    chatId: string | null,
    newMessages: ChatMessage[],
    meta?: { start?: number; total?: number; hasMore?: boolean },
  ) {
    if (meta) {
      historyStart.value = meta.start ?? 0
      historyTotal.value = meta.total ?? newMessages.length
      hasMoreHistory.value = meta.hasMore ?? false
    } else {
      historyStart.value = 0
      historyTotal.value = newMessages.length
      hasMoreHistory.value = false
    }
    loadMessagesForChatInner(chatId, newMessages)
  }

  /** 把更早的一页插到最前面 */
  function prependEarlier(earlier: ChatMessage[], meta: { start: number; hasMore: boolean }) {
    if (earlier.length) messages.value = [...earlier, ...messages.value]
    historyStart.value = meta.start
    hasMoreHistory.value = meta.hasMore
  }

  function loadMessagesForChatInner(chatId: string | null, newMessages: ChatMessage[]) {
    // 切换前先把旧对话的消息落到旧对话的键上
    if (chatId !== currentChatId.value) {
      if (saveTimer) clearTimeout(saveTimer)
      saveMessagesToStorage(currentChatId.value)
      currentChatId.value = chatId
    }
    messages.value = newMessages
    // 再以新对话的 id 存一份，保证刷新后能恢复
    saveMessagesToStorage(chatId)
  }

  /** localStorage 里这条对话一共有多少条消息（用于判断"加载更早"是否可用） */
  function getStoredMessageCount(): number {
    try {
      const raw = localStorage.getItem(getStorageKey(currentChatId.value))
      return raw ? (JSON.parse(raw) as unknown[]).length : 0
    } catch {
      return 0
    }
  }

  function hasEarlierMessages(): boolean {
    return getStoredMessageCount() > messages.value.length
  }

  function addMessage(msg: Omit<ChatMessage, 'id' | 'timestamp'>): ChatMessage {
    const newMsg: ChatMessage = {
      ...msg,
      id: Date.now().toString() + Math.random().toString(36).slice(2),
      timestamp: Date.now(),
    }
    messages.value.push(newMsg)
    return newMsg
  }

  function updateMessage(id: string, updates: Partial<ChatMessage>) {
    const idx = messages.value.findIndex(m => m.id === id)
    if (idx !== -1) {
      messages.value[idx] = { ...messages.value[idx], ...updates }
    }
  }

  function removeMessage(id: string) {
    const idx = messages.value.findIndex(m => m.id === id)
    if (idx !== -1) messages.value.splice(idx, 1)
  }

  function appendToMessage(id: string, chunk: string) {
    const idx = messages.value.findIndex(m => m.id === id)
    if (idx !== -1) {
      const updated = { ...messages.value[idx], content: messages.value[idx].content + chunk }
      messages.value[idx] = updated
    }
  }

  function clearMessages() {
    // 只清空当前视图并开一个新对话；
    // 不要删除旧对话的本地缓存——否则"新建对话"会把上一条对话的本地记录一并抹掉。
    // 先把旧对话当前内存里的消息落到它自己的键上（旧对话可能还在后台跑）。
    if (saveTimer) {
      clearTimeout(saveTimer)
      saveTimer = null
    }
    // 只有已落过对话 id 的会话才需要单独存档；临时新对话直接清掉即可
    if (currentChatId.value) saveMessagesToStorage(currentChatId.value)
    messages.value = []
    currentChatId.value = null
    historyStart.value = 0
    historyTotal.value = 0
    hasMoreHistory.value = false
    try {
      localStorage.removeItem(CURRENT_CHAT_KEY)
    } catch (e) {
      console.error('清除聊天消息失败:', e)
    }
  }

  function setMessages(newMessages: ChatMessage[]) {
    messages.value = newMessages
  }

  function setTask(task: TaskState | null) {
    currentTask.value = task
  }

  function setConnected(connected: boolean) {
    isConnected.value = connected
  }

  function setStreaming(streaming: boolean) {
    isStreaming.value = streaming
  }

  /**
   * 结束一次任务（完成 / 失败 / 取消统一走这里）
   * 1. 关闭 streaming 标志
   * 2. 把所有 streaming 中的 assistant 消息标记为 done
   * 3. 内容为空的 assistant streaming 消息直接移除
   * 4. 可选地在末尾追加一条 system 提示（比如"任务已取消"）
   */
  function finishTask(options?: { trailingSystemMessage?: string }) {
    isStreaming.value = false

    // 任务结束时仍在 running 的工具调用视为失败（避免永久"执行中"动画）
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role === 'tool' && m.toolStatus === 'running') {
        messages.value[i] = { ...m, toolStatus: 'error', toolResult: m.toolResult || '任务中断，工具未完成' }
      }
    }

    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role !== 'assistant') continue
      if (m.status === 'streaming') {
        if (!m.content || m.content.trim() === '') {
          messages.value.splice(i, 1)
        } else {
          messages.value[i] = { ...m, status: 'done' }
        }
      }
    }

    if (options?.trailingSystemMessage) {
      const msg: ChatMessage = {
        id: Date.now().toString() + Math.random().toString(36).slice(2),
        role: 'system',
        content: options.trailingSystemMessage,
        timestamp: Date.now(),
        status: 'done',
      }
      messages.value.push(msg)
    }
  }

  /**
   * 追加一条 assistant streaming 消息（用于 message_start 事件）
   */
  function startAssistantStream() {
    // 如果已经有 streaming 状态的 assistant 消息，就不创建新的
    // 整个任务期间只有一条 assistant 消息，避免用户以为结束了又冒出来一句
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role === 'assistant' && m.status === 'streaming') {
        isStreaming.value = true
        return m
      }
    }
    const msg = addMessage({ role: 'assistant', content: '', status: 'streaming' })
    isStreaming.value = true
    return msg
  }

  /**
   * 把 chunk 追加到最近一条 streaming 的 assistant 消息；
   * 若没有，则新建一条并写入。
   */
  function appendAssistantChunk(chunk: string) {
    let targetId: string | null = null
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role === 'assistant' && m.status === 'streaming') {
        targetId = m.id
        break
      }
    }
    if (targetId) {
      appendToMessage(targetId, chunk)
    } else {
      addMessage({ role: 'assistant', content: chunk, status: 'streaming' })
    }
    isStreaming.value = true
  }

  /**
   * 把最近一条 streaming 状态的 assistant 消息标记为 done（用于 message_end 事件）
   * 如果没有 streaming 状态的 assistant 消息，只关闭 isStreaming 标志
   */
  function endAssistantStream() {
    let targetId: string | null = null
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role === 'assistant' && m.status === 'streaming') {
        targetId = m.id
        break
      }
    }
    if (targetId) {
      updateMessage(targetId, { status: 'done' })
    }
    isStreaming.value = false
  }

  /**
   * 更新最近一条 tool 消息（用于 tool_result 事件）
   */
  function updateLastToolResult(result: string, status: 'success' | 'error') {
    let lastToolId: string | null = null
    for (let i = messages.value.length - 1; i >= 0; i--) {
      const m = messages.value[i]
      if (m.role === 'tool') {
        lastToolId = m.id
        break
      }
    }
    if (lastToolId) {
      updateMessage(lastToolId, {
        toolResult: result,
        toolStatus: status,
      })
    }
  }

  /**
   * 裁剪消息到某条用户消息之前（用于 regenerate）
   * 找到最后一条用户消息，保留其之前的所有消息
   */
  function truncateToLastUserMessage(): string | null {
    const last = [...messages.value].reverse().find(m => m.role === 'user')
    if (!last) return null
    const idx = messages.value.findIndex(m => m.id === last.id)
    messages.value = messages.value.slice(0, idx)
    return last.content
  }

  return {
    messages,
    currentTask,
    isConnected,
    isStreaming,
    inputText,
    currentChatId,
    messageCount,
    loadEarlier,
    loadMessagesForChat,
    prependEarlier,
    historyStart,
    hasMoreHistory,
    historyTotal,
    loadingHistory,
    getStoredMessageCount,
    hasEarlierMessages,
    addMessage,
    updateMessage,
    removeMessage,
    appendToMessage,
    clearMessages,
    setMessages,
    setTask,
    setConnected,
    setStreaming,
    finishTask,
    startAssistantStream,
    appendAssistantChunk,
    endAssistantStream,
    updateLastToolResult,
    truncateToLastUserMessage,
  }
})
