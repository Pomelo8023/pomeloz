/**
 * 日志工具 - 开发环境输出，生产环境禁用
 * 用法：
 *   import { logger } from '@/utils/logger'
 *   logger.log('消息')
 *   logger.warn('警告')
 *   logger.error('错误')
 */

const isDev = import.meta.env.DEV

function log(...args: unknown[]) {
  if (isDev) console.log('[PomeloZ]', ...args)
}

function warn(...args: unknown[]) {
  if (isDev) console.warn('[PomeloZ]', ...args)
}

function error(...args: unknown[]) {
  // error 始终输出，方便排查问题
  console.error('[PomeloZ]', ...args)
}

function debug(...args: unknown[]) {
  if (isDev) console.debug('[PomeloZ]', ...args)
}

export const logger = {
  log,
  warn,
  error,
  debug,
}

export default logger
