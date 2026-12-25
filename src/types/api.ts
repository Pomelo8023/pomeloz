export interface DeliveredFile {
  url: string
  name?: string
  path?: string
  size?: number
  inline?: boolean
  ext?: string
  note?: string
  [key: string]: unknown
}

export interface MemoryItem {
  id?: string
  content?: string
  text?: string
  summary?: string
  created_at?: string | number
  [key: string]: unknown
}

export interface BrowserDirItem {
  name?: string
  path: string
}

export interface VersionBackup {
  id: string
  version?: string
  label?: string
  created_at?: number
  has_dist?: boolean
  available?: boolean
  [key: string]: unknown
}

export interface UpdateInfo {
  version?: string
  mode?: string
  can_self_update?: boolean
  update_manifest_url?: string
  backups?: VersionBackup[]
  [key: string]: unknown
}

export interface UpdateCheckInfo {
  update_available?: boolean
  current_version?: string
  latest_version?: string
  notes?: string
  message?: string
  sha256?: string
  signed?: boolean
  [key: string]: unknown
}

export interface ProviderIssue {
  name?: string
  model?: string
  ok?: boolean
  error?: string
  message?: string
  [key: string]: unknown
}

export interface MonitorErrorItem {
  error_type?: string
  message?: string
  timestamp: number
  stack?: string
  [key: string]: unknown
}

export interface MonitorStats {
  total_requests?: number
  error_rate?: number
  avg_duration_ms?: number
  [key: string]: unknown
}

export interface CustomToolItem {
  name: string
  description?: string
  code: string
  enabled: boolean
  [key: string]: unknown
}

export interface ToolCallRecord {
  id?: string
  tool_call_id?: string
  type?: string
  function?: { name?: string; arguments?: string }
  name?: string
  args?: Record<string, unknown>
}

export interface QuestionInput {
  question?: string
  header?: string
  options?: Array<string | Record<string, unknown>>
  multi_select?: boolean
  multiSelect?: boolean
  allow_custom?: boolean
  allowCustom?: boolean
  request_id?: string
  requestId?: string
  task_id?: string
  selected?: unknown[]
  custom?: string
  skipped?: boolean
  answered?: boolean
  expired?: boolean
  [key: string]: unknown
}

export interface ConfirmInput {
  task_id?: string
  request_id?: string
  tool_name?: string
  description?: string
  tool_args?: Record<string, unknown>
  rule_label?: string
  [key: string]: unknown
}

export interface RuntimeSnapshot {
  active?: boolean
  pending_confirm?: ConfirmInput | null
  pending_question?: QuestionInput | null
  stream?: { full_text?: string; round?: number } | null
  queued?: boolean
  queue_position?: number
  [key: string]: unknown
}

export interface ModelCallTrace {
  ok?: boolean
  round?: number
  provider?: string
  model?: string
  fallback?: boolean
  elapsed?: number
  total_tokens?: number
  [key: string]: unknown
}

export interface TraceEntry {
  ts?: number
  tool?: string
  ok?: boolean
  elapsed?: number
  cached?: boolean
  args?: Record<string, unknown>
  mark?: string
  detail?: string
  model_call?: ModelCallTrace
  [key: string]: unknown
}

export interface TraceSummary {
  tool_calls?: number
  model_calls?: number
  model_time?: number
  total_tokens?: number
  prompt_tokens?: number
  completion_tokens?: number
  model_failed?: number
  model_fallbacks?: number
  [key: string]: unknown
}

export interface TraceData {
  summary: TraceSummary
  entries: TraceEntry[]
  [key: string]: unknown
}

export interface RouteEndpoint {
  provider?: string
  model?: string
}

export interface RouteInfo {
  mode?: string
  primary?: RouteEndpoint
  fallbacks?: RouteEndpoint[]
  reason?: string
  [key: string]: unknown
}

export interface RollbackInfo {
  available?: boolean
  rolled_back_at?: string
  count?: number
  modified?: number
  created?: number
  by_shell?: number
  skipped?: number
  [key: string]: unknown
}

export interface CheckpointItem {
  name: string
  size: number
  original?: string
  [key: string]: unknown
}
