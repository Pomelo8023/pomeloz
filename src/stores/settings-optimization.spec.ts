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
      { name: 'agnes', base_url: 'https://api.agnes-ai.cn/v1', model: 'agnes-3.0-flash', enabled: true, has_api_key: true },
    ], 'agnes')
    const p = store.providers.find(x => x.name === 'agnes')!
    expect(p.baseUrl).toBe('https://api.agnes-ai.cn/v1')
    expect(p.hasApiKey).toBe(true)
    expect(p.apiKey).toBe('')
    expect(store.currentProvider).toBe('agnes')
  })

  it('密钥池：同步脱敏状态，保存时用 keyPlan 表达保留/替换/删除/新增，明文不落 localStorage', async () => {
    let sentBody: any = null
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes('/providers') && init?.method === 'POST') {
        sentBody = JSON.parse(String(init.body || '{}'))
      }
      return new Response(JSON.stringify({ status: 'ok', providers: [] }), { status: 200 })
    }))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    store.applyServerProviders([
      {
        name: 'agnes', base_url: 'https://api.agnes-ai.cn/v1', model: 'agnes-3.0-flash',
        enabled: true, has_api_key: true, key_count: 3,
        keys: [
          { masked: 'sk-1…aaaa', state: 'ok', cooldown_seconds: 0 },
          { masked: 'sk-2…bbbb', state: 'auth_failed', cooldown_seconds: 3000 },
          { masked: 'sk-3…cccc', state: 'cooling', cooldown_seconds: 42 },
        ],
      },
    ], 'agnes')
    const p = store.providers.find(x => x.name === 'agnes')!
    expect(p.keys?.length).toBe(3)
    expect(p.keyCount).toBe(3)
    expect(p.keys?.[1].state).toBe('auth_failed')

    // 保留第 0 把、替换第 1 把、删除第 2 把，再新增一把
    p.keyEdits = { 1: 'sk-replaced-secret' }
    p.removedKeys = [2]
    p.newKeys = ['sk-added-secret']
    const ok = await store.saveSettings({ syncProviders: true })
    expect(ok).toBe(true)
    const agnes = sentBody.providers.find((x: any) => x.name === 'agnes')
    expect(agnes.keyPlan).toEqual([0, 'sk-replaced-secret', 'sk-added-secret'])
    expect(agnes.apiKey).toBe('')
    const saved = localStorage.getItem('pomeloz-settings') || ''
    expect(saved).not.toContain('sk-replaced-secret')
    expect(saved).not.toContain('sk-added-secret')

    // 以后端为准同步回来后，本次编辑暂存被清空
    store.applyServerProviders([
      { name: 'agnes', base_url: 'https://api.agnes-ai.cn/v1', model: 'agnes-3.0-flash', enabled: true, has_api_key: true, key_count: 2, keys: [] },
    ], 'agnes')
    const p2 = store.providers.find(x => x.name === 'agnes')!
    expect(p2.keyEdits).toBeUndefined()
    expect(p2.newKeys).toBeUndefined()
    expect(p2.removedKeys).toBeUndefined()
  })

  it('密钥池：没改动时按原顺序保留（keyPlan 为旧下标），没配过 Key 的新模型不传 keyPlan', async () => {
    let sentBody: any = null
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      if (String(url).includes('/providers') && init?.method === 'POST') {
        sentBody = JSON.parse(String(init.body || '{}'))
      }
      return new Response(JSON.stringify({ status: 'ok', providers: [] }), { status: 200 })
    }))
    const { useSettingsStore } = await import('@/stores/settings')
    const store = useSettingsStore()
    store.apiToken = 'tok'
    store.applyServerProviders([
      {
        name: 'agnes', base_url: 'https://api.agnes-ai.cn/v1', model: 'agnes-3.0-flash',
        enabled: true, has_api_key: true, key_count: 2,
        keys: [
          { masked: 'sk-1…aaaa', state: 'ok' },
          { masked: 'sk-2…bbbb', state: 'ok' },
        ],
      },
    ], 'agnes')
    store.providers.push({ name: 'deepseek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', apiKey: '', enabled: false })
    await store.saveSettings({ syncProviders: true })
    expect(sentBody.providers.find((x: any) => x.name === 'agnes').keyPlan).toEqual([0, 1])
    expect(sentBody.providers.find((x: any) => x.name === 'deepseek').keyPlan).toBeUndefined()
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