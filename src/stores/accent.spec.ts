import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { ACCENTS, DEFAULT_ACCENT, normalizeAccent, accentLabel } from '@/utils/accent'

/**
 * 主题色（方案 C）：默认柚子绿，可切 暖阳橙 / 海湾蓝 / 葡萄紫 / 石墨灰；
 * 选择立即写到 html[data-accent]（驱动 App.vue 里的 CSS 变量覆盖块），并落 localStorage。
 */
describe('主题色 accent', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.restoreAllMocks()
    document.documentElement.removeAttribute('data-accent')
    document.documentElement.className = ''
  })

  it('默认主题色是柚子绿，非法/缺失值回落 green', () => {
    expect(DEFAULT_ACCENT).toBe('green')
    expect(ACCENTS.map((a) => a.id)).toEqual(['green', 'orange', 'blue', 'purple', 'gray'])
    expect(normalizeAccent(undefined)).toBe('green')
    expect(normalizeAccent('')).toBe('green')
    expect(normalizeAccent('neon-pink')).toBe('green')
    expect(normalizeAccent('orange')).toBe('orange')
    expect(accentLabel('green')).toBe('柚子绿')
    expect(accentLabel('orange')).toBe('暖阳橙')
  })

  it('setAccent 立即写 html[data-accent]，保存后进入 localStorage，loadSettings 能恢复', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ status: 'ok' }), { status: 200 })))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()

    // 默认柚子绿
    expect(store.accent).toBe('green')
    store.loadSettings()
    expect(document.documentElement.dataset.accent).toBe('green')

    // 切橙色：立即生效
    store.setAccent('orange')
    expect(store.accent).toBe('orange')
    expect(document.documentElement.dataset.accent).toBe('orange')

    await store.saveSettings()
    expect(localStorage.getItem('pomeloz-settings') || '').toContain('"accent":"orange"')

    // 模拟重启：清掉内存状态和 DOM，再 loadSettings 从 localStorage 恢复
    store.accent = 'green'
    document.documentElement.removeAttribute('data-accent')
    store.loadSettings()
    expect(store.accent).toBe('orange')
    expect(document.documentElement.dataset.accent).toBe('orange')

    // 老版本存档（没有 accent 字段）→ 默认回到柚子绿
    const legacy = JSON.parse(localStorage.getItem('pomeloz-settings') || '{}')
    delete legacy.accent
    localStorage.setItem('pomeloz-settings', JSON.stringify(legacy))
    store.accent = 'purple'
    store.loadSettings()
    expect(store.accent).toBe('green')
    expect(document.documentElement.dataset.accent).toBe('green')
  })
})