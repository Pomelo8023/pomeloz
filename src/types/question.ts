export interface QuestionOption {
  label: string
  description?: string
}

/** ask_user 工具弹出的内联选项卡片数据（同时用于实时事件和历史回放） */
export interface QuestionPayload {
  /** 后端生成的请求编号，作答与恢复都靠它对应 */
  requestId: string
  taskId?: string
  header?: string
  question: string
  options: QuestionOption[]
  multiSelect: boolean
  allowCustom: boolean
  answered?: boolean
  selected?: string[]
  custom?: string
  /** 用户点了「跳过，让 AI 自己决定」 */
  skipped?: boolean
  expired?: boolean
}