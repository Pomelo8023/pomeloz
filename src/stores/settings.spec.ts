import { describe, it, expect, beforeEach, vi } from 'vitest'

/**
 * 桌面端判定：Tauri 窗口的 origin 是 http://tauri.localhost，
 * 以前用 hostname === 'localhost' 判断会把桌面端当成手机，直接卡在配对墙。
 */
describe('isDesktopEnv / 回环地址判定', () => {
  beforeEach(() => {
    vi.resetModules()
    localStorage.clear()
  })

  it('localhost / 127.0.0.1 / tauri.localhost 都算桌面端', async () => {
    const mod = await import('@/stores/settings')
    expect(mod.isDesktopHost('localhost')).toBe(true)
    expect(mod.isDesktopHost('127.0.0.1')).toBe(true)
    expect(mod.isDesktopHost('tauri.localhost')).toBe(true)
    expect(mod.isDesktopHost('192.168.1.9')).toBe(false)
  })
})
