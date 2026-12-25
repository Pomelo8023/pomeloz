/**
 * 前端监控模块 - 错误监控和性能监控
 */

export interface FrontendError {
  timestamp: string
  type: string
  message: string
  stack?: string
  url?: string
}

export interface FrontendPerf {
  timestamp: string
  operation: string
  duration_ms: number
  success: boolean
}

const MAX_ERRORS = 100
const MAX_PERF = 1000

const recentErrors: FrontendError[] = []
const recentPerf: FrontendPerf[] = []

/**
 * 记录前端错误
 */
export function logError(type: string, message: string, stack?: string) {
  const error: FrontendError = {
    timestamp: new Date().toISOString(),
    type,
    message,
    stack,
    url: typeof window !== 'undefined' ? window.location.href : undefined,
  }
  recentErrors.push(error)
  if (recentErrors.length > MAX_ERRORS) {
    recentErrors.shift()
  }
  console.error(`[Frontend Error][${type}] ${message}`, stack)
}

/**
 * 记录前端性能数据
 */
export function logPerf(operation: string, durationMs: number, success = true) {
  const perf: FrontendPerf = {
    timestamp: new Date().toISOString(),
    operation,
    duration_ms: Math.round(durationMs * 100) / 100,
    success,
  }
  recentPerf.push(perf)
  if (recentPerf.length > MAX_PERF) {
    recentPerf.shift()
  }
}

/**
 * 获取最近的错误
 */
export function getRecentErrors(limit = 20): FrontendError[] {
  return recentErrors.slice(-limit)
}

/**
 * 获取最近的性能数据
 */
export function getRecentPerf(limit = 50): FrontendPerf[] {
  return recentPerf.slice(-limit)
}

/**
 * 获取性能统计
 */
export function getPerfStats() {
  if (recentPerf.length === 0) {
    return {
      total_requests: 0,
      success_rate: 0,
      avg_duration_ms: 0,
      p50_duration_ms: 0,
      p95_duration_ms: 0,
      p99_duration_ms: 0,
    }
  }

  const durations = recentPerf.map((p) => p.duration_ms).sort((a, b) => a - b)
  const total = recentPerf.length
  const success = recentPerf.filter((p) => p.success).length

  const percentile = (data: number[], p: number) => {
    if (data.length === 0) return 0
    const k = (data.length - 1) * p
    const f = Math.floor(k)
    const c = k - f
    if (f + 1 < data.length) {
      return data[f] + (data[f + 1] - data[f]) * c
    }
    return data[f]
  }

  return {
    total_requests: total,
    success_rate: Math.round((success / total) * 10000) / 100,
    avg_duration_ms: Math.round((durations.reduce((a, b) => a + b, 0) / total) * 100) / 100,
    p50_duration_ms: Math.round(percentile(durations, 0.5) * 100) / 100,
    p95_duration_ms: Math.round(percentile(durations, 0.95) * 100) / 100,
    p99_duration_ms: Math.round(percentile(durations, 0.99) * 100) / 100,
  }
}

/**
 * 清空监控数据
 */
export function clearMonitor() {
  recentErrors.length = 0
  recentPerf.length = 0
}

/**
 * 初始化全局错误监听
 */
export function initErrorMonitoring() {
  if (typeof window === 'undefined') return

  // 监听未捕获的异常
  window.addEventListener('error', (event) => {
    logError(
      'UncaughtError',
      event.message || 'Unknown error',
      event.error?.stack,
    )
  })

  // 监听未处理的 Promise 拒绝
  window.addEventListener('unhandledrejection', (event) => {
    logError(
      'UnhandledRejection',
      event.reason?.message || String(event.reason),
      event.reason?.stack,
    )
  })
}

/**
 * 性能计时器
 */
export class PerformanceTimer {
  private startTime: number
  private operation: string

  constructor(operation: string) {
    this.operation = operation
    this.startTime = performance.now()
  }

  end(success = true) {
    const duration = performance.now() - this.startTime
    logPerf(this.operation, duration, success)
    return duration
  }
}
