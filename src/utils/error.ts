// 从 catch / Promise.reject 捕获到的 unknown 值里安全提取可读错误信息。
export function errorMessage(e: unknown, fallback = ''): string {
  if (e instanceof Error && e.message) return e.message
  if (typeof e === 'string' && e) return e
  if (e && typeof e === 'object' && 'message' in e) {
    const m = (e as { message?: unknown }).message
    if (typeof m === 'string' && m) return m
  }
  return fallback
}

export function errorName(e: unknown): string {
  return e instanceof Error ? e.name : ''
}
