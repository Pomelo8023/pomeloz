import { describe, it, expect, beforeEach, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

describe('模型配置单源与密钥保护', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('自动保存设置不会提交模型列表，也不会把密钥写入 localStorage', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      calls.push(String(url))
      return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
    }))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    store.providers[0].apiKey = 'sk-secret-value'
    const ok = await store.saveSettings()
    expect(ok).toBe(true)
    expect(calls.some(u => u.includes('/providers'))).toBe(false)
    expect(calls.some(u => u.includes('/settings'))).toBe(true)
    const saved = localStorage.getItem('pomeloz-settings') || ''
    expect(saved).toContain('"providers"')
    expect(saved).not.toContain('sk-secret-value')
  })

  it('显式保存模型配置时才提交 providers', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      calls.push(String(url))
      return new Response(JSON.stringify({ status: 'ok', providers: [] }), { status: 200 })
    }))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    const ok = await store.saveSettings({ syncProviders: true })
    expect(ok).toBe(true)
    expect(calls.some(u => u.includes('/providers'))).toBe(true)
  })

  it('后端 provider 元数据同步回来后不泄露密钥，仅标记 hasApiKey', async () => {
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.applyServerProviders([
      { name: 'agnes', base_url: 'https://apihub.agnes-ai.cn/v1', model: 'agnes-3.0-flash', enabled: true, has_api_key: true },
    ], 'agnes')
    const p = store.providers.find(x => x.name === 'agnes')!
    expect(p.baseUrl).toBe('https://apihub.agnes-ai.cn/v1')
    expect(p.hasApiKey).toBe(true)
    expect(p.apiKey).toBe('')
    expect(store.currentProvider).toBe('agnes')
  })

  it('切换全部允许会一次提交档位和三个自动批准开关', async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes('/safety/setup')) {
        const body = JSON.parse(String(init?.body || '{}'))
        if (body.level === 'relaxed') {
          return new Response(JSON.stringify({
            status: 'ok',
            level: 'relaxed',
            applied: {
              safety_level: 'relaxed',
              auto_approve_read_only: true,
              auto_approve_file_ops: true,
              auto_approve_shell: true,
            },
          }), { status: 200 })
        }
      }
      return new Response(JSON.stringify({ status: 'ok' }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    const ok = await store.applySafetyPreset('relaxed')
    expect(ok).toBe(true)
    expect(store.safetyLevel).toBe('relaxed')
    expect(store.autoApproveFileOps).toBe(true)
    expect(store.autoApproveShell).toBe(true)
    const call = fetchMock.mock.calls.find(c => String(c[0]).includes('/safety/setup'))
    expect(call).toBeTruthy()
    expect(JSON.parse(String((call?.[1] as RequestInit | undefined)?.body || '{}'))).toEqual({ level: 'relaxed' })
  })

  it('启动时从后端同步真实安全档位', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({
      level: 'normal',
      current_flags: {
        auto_approve_read_only: true,
        auto_approve_file_ops: true,
        auto_approve_shell: false,
      },
    }), { status: 200 })))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    await store.syncSafetyFromBackend()
    expect(store.safetyLevel).toBe('normal')
    expect(store.autoApproveFileOps).toBe(true)
    expect(store.autoApproveShell).toBe(false)
  })
})