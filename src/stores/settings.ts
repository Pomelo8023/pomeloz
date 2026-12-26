import { defineStore } from 'pinia'
import { ref } from 'vue'
import { DEFAULT_ACCENT, normalizeAccent, type AccentId } from '@/utils/accent'

export interface ProviderKeyInfo {
  /** 脱敏后的 Key（如 sk-U…KI49），后端永远不返回明文 */
  masked: string
  /** 运行状态：ok 正常 / cooling 限流冷却中 / auth_failed 已失效 / error 异常 */
  state?: string
  cooldown_seconds?: number
}

export interface ProviderConfig {
  name: string
  baseUrl: string
  model: string
  apiKey: string
  enabled: boolean
  /** 后端是否已保存该模型的密钥（真实密钥只留在后端，不进 localStorage） */
  hasApiKey?: boolean
  /** 后端密钥池：按保存顺序排列（脱敏 + 状态） */
  keys?: ProviderKeyInfo[]
  keyCount?: number
  /** 本次编辑暂存：替换旧池第 i 把 Key 的新明文（只放内存，不落 localStorage） */
  keyEdits?: Record<number, string>
  /** 本次编辑暂存：新增待保存的 Key 明文（只放内存） */
  newKeys?: string[]
  /** 本次编辑暂存：要删除的旧池下标 */
  removedKeys?: number[]
}

/** 把密钥池编辑结果写成后端认识的有序 keyPlan：
 *  数字 = 沿用旧池该下标的 Key；字符串 = 新的明文 Key。
 *  没改动过（或只是原样保存）就返回 undefined —— 后端保留原池，避免用旧快照覆盖别处新加的 Key。 */
export function buildKeyPlan(p: ProviderConfig): Array<string | number> | undefined {
  const saved = Array.isArray(p.keys) ? p.keys : []
  const removed = new Set(p.removedKeys || [])
  const edits = p.keyEdits || {}
  const editedIdx = Object.keys(edits).filter(k => (edits[Number(k)] || '').trim().length > 0)
  const added = (p.newKeys || []).map(k => (k || '').trim()).filter(Boolean)
  if (removed.size === 0 && editedIdx.length === 0 && added.length === 0) return undefined
  const plan: Array<string | number> = []
  saved.forEach((_, i) => {
    if (removed.has(i)) return
    const edit = (edits[i] || '').trim()
    plan.push(edit || i)
  })
  for (const k of added) plan.push(k)
  return plan
}

  /** Tauri 打包后窗口停在 http://tauri.localhost，它既不是 localhost 也不是 127.0.0.1，
 *  以前所有"本机"判断都靠 hostname 字面比较，结果电脑端被当成手机、直接卡在配对墙上。
 *  这里统一成一处判断，别再散落着写。 */
const DESKTOP_HOSTS = ['localhost', '127.0.0.1', '::1', 'tauri.localhost', 'localhost.localdomain']
export const LOOPBACK_BACKEND = 'http://127.0.0.1:8765'

export function isTauriShell(): boolean {
  try {
    return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
  } catch {
    return false
  }
}

export function isDesktopEnv(): boolean {
  if (typeof window === 'undefined') return false
  if (isTauriShell()) return true
  return isDesktopHost(window.location.hostname)
}

export function isDesktopHost(hostname: string): boolean {
  return DESKTOP_HOSTS.includes((hostname || '').toLowerCase())
}

export const useSettingsStore = defineStore('settings', () => {
  const darkMode = ref(true)
  /** 主题色：默认柚子绿，可在 设置 → 外观 切换，落 localStorage */
  const accent = ref<AccentId>(DEFAULT_ACCENT)
  const backendUrl = ref('')
  const apiToken = ref('')  // API 访问令牌
  const mode = ref<'cloud' | 'local' | 'hybrid'>('hybrid')
  const providers = ref<ProviderConfig[]>([
    { name: 'agnes', baseUrl: 'https://api.agnes-ai.cn/v1', model: 'agnes-3.0-flash', apiKey: '', enabled: true },
    { name: 'glm', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash', apiKey: '', enabled: true },
    { name: 'glm4v', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4v-flash', apiKey: '', enabled: true },
    { name: 'deepseek', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat', apiKey: '', enabled: false },
    { name: 'ollama', baseUrl: 'http://localhost:11434/v1', model: 'qwen2.5-coder:7b', apiKey: 'ollama', enabled: false },
  ])
  const currentProvider = ref('agnes')
  const safetyLevel = ref<'strict' | 'normal' | 'relaxed'>('normal')
  const safetyApplying = ref(false)
  const autoApproveReadOnly = ref(true)
  const autoApproveFileOps = ref(false)
  const autoApproveShell = ref(false)
  const confirmationWindowMinutes = ref(0)
  // 记忆
  const longTermMemory = ref(true)
  const projectMemory = ref(true)
  // 工具
  const enableFileTools = ref(true)
  const enableShellTools = ref(true)
  const enableGitTools = ref(true)
  // 模型没有视觉能力时用本地 OCR 读截图
  const ocrFallback = ref(true)

  function toggleDarkMode() {
    darkMode.value = !darkMode.value
    applyThemeToDom(darkMode.value)
    settingsStoreSaveTrigger()
  }

  /** 切换主题色：立即生效并自动保存 */
  function setAccent(id: AccentId) {
    accent.value = normalizeAccent(id)
    applyThemeToDom(darkMode.value)
    settingsStoreSaveTrigger()
  }

  /** 将深色/浅色与主题色同步到 documentElement（App.vue 的 theme 类由响应式派生，自动同步） */
  function applyThemeToDom(isDark: boolean) {
    document.documentElement.classList.toggle('dark', isDark)
    document.documentElement.classList.toggle('light', !isDark)
    document.documentElement.dataset.accent = accent.value
  }

  // 防抖自动保存（避免 loadSettings 时误触）
  let saveTimer: ReturnType<typeof setTimeout> | null = null
  function settingsStoreSaveTrigger() {
    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = setTimeout(() => {
      saveSettings()
      saveTimer = null
    }, 300)
  }

  /** fetch 封装（所有后端请求统一走这里） */
  async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
    const headers = new Headers(options.headers || {})
    if (options.body && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json')
    }
    // 添加 API Token 认证
    if (apiToken.value) {
      headers.set('X-PomeloZ-Token', apiToken.value)
    }
    // 兼容两种写法：'/tasks/x' 和 '/api/tasks/x'，统一补成 /api 前缀
    const fullPath = path.startsWith('/api/') || path === '/api' ? path : `/api${path.startsWith('/') ? '' : '/'}${path}`
    return fetch(`${backendUrl.value}${fullPath}`, { ...options, headers })
  }

  /** 以后端配置为准同步模型元数据（baseUrl/model/enabled/hasApiKey/密钥池），绝不回传/覆盖密钥 */
  function applyServerProviders(
    serverList: Array<{ name?: string; model?: string; base_url?: string; has_api_key?: boolean; enabled?: boolean; keys?: ProviderKeyInfo[]; key_count?: number }>,
    current?: string,
  ) {
    if (!Array.isArray(serverList)) return
    const cleanKeys = (sp: { keys?: ProviderKeyInfo[] }): ProviderKeyInfo[] =>
      Array.isArray(sp.keys)
        ? sp.keys.map(k => ({ masked: String(k?.masked || ''), state: String(k?.state || 'ok'), cooldown_seconds: Number(k?.cooldown_seconds || 0) }))
        : []
    for (const sp of serverList) {
      if (!sp?.name) continue
      const keys = cleanKeys(sp)
      const idx = providers.value.findIndex(p => p.name === sp.name)
      if (idx >= 0) {
        const local = providers.value[idx]
        providers.value[idx] = {
          ...local,
          baseUrl: sp.base_url || local.baseUrl,
          model: sp.model || local.model,
          enabled: !!sp.enabled,
          hasApiKey: !!sp.has_api_key,
          keys,
          keyCount: typeof sp.key_count === 'number' ? sp.key_count : keys.length,
          // 以后端为准刷新后，清掉本次编辑暂存（已保存或已放弃）
          keyEdits: undefined,
          newKeys: undefined,
          removedKeys: undefined,
        }
      } else {
        providers.value.push({
          name: sp.name,
          baseUrl: sp.base_url || '',
          model: sp.model || '',
          apiKey: '',
          enabled: !!sp.enabled,
          hasApiKey: !!sp.has_api_key,
          keys,
          keyCount: typeof sp.key_count === 'number' ? sp.key_count : keys.length,
        })
      }
    }
    if (current) currentProvider.value = current
  }

  async function syncProvidersFromBackend() {
    try {
      const r = await apiFetch('/providers')
      if (!r.ok) return
      const data = await r.json()
      applyServerProviders(data.providers || [], data.current)
    } catch {
      /* 离线时保留本地缓存 */
    }
  }

  /** 从后端读取当前真实安全等级与开关，避免别的设备改过之后本机还显示旧档位 */
  async function syncSafetyFromBackend() {
    try {
      const r = await apiFetch('/safety/setup')
      if (!r.ok) return
      const data = await r.json()
      if (data?.level) safetyLevel.value = data.level
      const flags = data?.current_flags || {}
      if (typeof flags.auto_approve_read_only === 'boolean') {
        autoApproveReadOnly.value = flags.auto_approve_read_only
      }
      if (typeof flags.auto_approve_file_ops === 'boolean') {
        autoApproveFileOps.value = flags.auto_approve_file_ops
      }
      if (typeof flags.auto_approve_shell === 'boolean') {
        autoApproveShell.value = flags.auto_approve_shell
      }
    } catch {
      /* 后端未就绪时保留本地状态 */
    }
  }

  /** 切换安全档位：一次调用把等级和三个自动批准开关一起落到后端 */
  async function applySafetyPreset(level: 'strict' | 'normal' | 'relaxed'): Promise<boolean> {
    if (safetyApplying.value) return false
    safetyApplying.value = true
    try {
      const r = await apiFetch('/safety/setup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ level }),
      })
      const data = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(String((data as { detail?: string })?.detail || '切换失败，请重试'))
      const applied = ((data as { applied?: Record<string, unknown> })?.applied || {})
      safetyLevel.value = (applied.safety_level === 'strict' || applied.safety_level === 'normal' || applied.safety_level === 'relaxed') ? applied.safety_level : level
      if (typeof applied.auto_approve_read_only === 'boolean') {
        autoApproveReadOnly.value = applied.auto_approve_read_only
      }
      if (typeof applied.auto_approve_file_ops === 'boolean') {
        autoApproveFileOps.value = applied.auto_approve_file_ops
      }
      if (typeof applied.auto_approve_shell === 'boolean') {
        autoApproveShell.value = applied.auto_approve_shell
      }
      await saveSettings()
      return true
    } finally {
      safetyApplying.value = false
    }
  }

  function updateProvider(name: string, updates: Partial<ProviderConfig>) {
    const idx = providers.value.findIndex(p => p.name === name)
    if (idx !== -1) {
      providers.value[idx] = { ...providers.value[idx], ...updates }
    }
  }

  async function saveSettings(options: { syncProviders?: boolean } = {}): Promise<boolean> {
    let ok = true
    // 密钥只存后端，不落 localStorage（主题切换/自动保存也不会把 key 写进浏览器存储或误覆盖后端配置）
    const safeProviders = providers.value.map(p => ({
      name: p.name,
      baseUrl: p.baseUrl,
      model: p.model,
      apiKey: '',
      enabled: p.enabled,
      hasApiKey: !!p.hasApiKey,
    }))
    const settingsData = {
      darkMode: darkMode.value,
      accent: accent.value,
      backendUrl: backendUrl.value,
      apiToken: apiToken.value,
      mode: mode.value,
      providers: safeProviders,
      safetyLevel: safetyLevel.value,
      autoApproveReadOnly: autoApproveReadOnly.value,
      autoApproveFileOps: autoApproveFileOps.value,
      autoApproveShell: autoApproveShell.value,
      confirmationWindowMinutes: confirmationWindowMinutes.value,
      longTermMemory: longTermMemory.value,
      projectMemory: projectMemory.value,
      enableFileTools: enableFileTools.value,
      enableShellTools: enableShellTools.value,
      enableGitTools: enableGitTools.value,
      ocrFallback: ocrFallback.value,
    }
    localStorage.setItem('pomeloz-settings', JSON.stringify(settingsData))

    // 只有设置页点「保存配置」才提交模型列表；
    // 切主题、配对 token 等自动保存不再误覆盖后端 providers.yaml
    if (options.syncProviders) {
      try {
        const r = await apiFetch('/providers', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            // 密钥池：keyPlan 里数字=沿用后端旧 Key，字符串=新增/替换的明文；
            // 没动过密钥池就不传（后端保留原池）。兼容旧字段 apiKey。
            providers: providers.value.map(p => {
              const plan = buildKeyPlan(p)
              const base = {
                name: p.name,
                baseUrl: p.baseUrl,
                model: p.model,
                enabled: p.enabled,
                hasApiKey: !!p.hasApiKey,
                apiKey: p.apiKey || '',
              }
              return plan !== undefined ? { ...base, keyPlan: plan } : base
            }),
            mode: mode.value,
          }),
        })
        if (!r.ok) ok = false
      } catch (e) {
        ok = false
        console.error('同步配置到后端失败:', e)
      }
    }

    // 安全 / 工具开关以前只写 localStorage，后端从来不读，等于没保存。
    // 现在真正落到 ~/.pomeloz/config/settings.json。
    try {
      const r = await apiFetch('/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          safety_level: safetyLevel.value,
          auto_approve_read_only: autoApproveReadOnly.value,
          auto_approve_file_ops: autoApproveFileOps.value,
          auto_approve_shell: autoApproveShell.value,
          confirmation_window_minutes: confirmationWindowMinutes.value,
          long_term_memory: longTermMemory.value,
          project_memory: projectMemory.value,
          enable_file_tools: enableFileTools.value,
          enable_shell_tools: enableShellTools.value,
          enable_git_tools: enableGitTools.value,
          ocr_fallback: ocrFallback.value,
        }),
      })
      if (!r.ok) ok = false
    } catch (e) {
      ok = false
      console.error('同步界面设置到后端失败:', e)
    }
    return ok
  }

  function loadSettings() {
    const saved = localStorage.getItem('pomeloz-settings')
    if (saved) {
      try {
        const data = JSON.parse(saved)
        darkMode.value = data.darkMode ?? true
        accent.value = normalizeAccent(data.accent)
        backendUrl.value = data.backendUrl ?? ''
        apiToken.value = data.apiToken ?? ''
        // 桌面端（含打包后的 tauri.localhost）后端永远在本机回环口
        if (isDesktopEnv()) {
          if (!backendUrl.value || /tauri\.localhost/.test(backendUrl.value)) {
            backendUrl.value = LOOPBACK_BACKEND
          }
        } else {
          // 手机端：把存档里的 localhost 换成当前访问的局域网 IP
          const host = window.location.hostname
          if (host !== 'localhost' && host !== '127.0.0.1' && backendUrl.value.includes('localhost')) {
            backendUrl.value = backendUrl.value.replace('localhost', host).replace('127.0.0.1', host)
          }
        }
        mode.value = data.mode ?? 'hybrid'
        if (Array.isArray(data.providers)) {
          // 以用户保存的为准，但补齐内置 Provider（老版本 localStorage 里没有 glm4v，
          // 保存时会把后端的视觉模型整体覆盖掉）
          const saved: ProviderConfig[] = data.providers.map((p: ProviderConfig) => ({
            ...p,
            apiKey: '',
            // 暂存编辑与旧状态不落盘，等后端同步回来
            keyEdits: undefined,
            newKeys: undefined,
            removedKeys: undefined,
            keys: undefined,
          }))
          const names = new Set(saved.map(p => p.name))
          const merged = [...saved]
          for (const p of providers.value) {
            if (!names.has(p.name)) merged.push({ ...p, enabled: false })
          }
          providers.value = merged
        }
        safetyLevel.value = data.safetyLevel ?? 'normal'
        autoApproveReadOnly.value = data.autoApproveReadOnly ?? true
        autoApproveFileOps.value = data.autoApproveFileOps ?? false
        autoApproveShell.value = data.autoApproveShell ?? false
        confirmationWindowMinutes.value = data.confirmationWindowMinutes ?? 0
        longTermMemory.value = data.longTermMemory ?? true
        projectMemory.value = data.projectMemory ?? true
        enableFileTools.value = data.enableFileTools ?? true
        enableShellTools.value = data.enableShellTools ?? true
        enableGitTools.value = data.enableGitTools ?? true
        ocrFallback.value = data.ocrFallback ?? true
        // 应用主题到 DOM（含 documentElement + .pomeloz-app）
        applyThemeToDom(darkMode.value)
      } catch (e) {
        console.error('Failed to load settings', e)
      }
    } else {
      // 默认深色模式 + 柚子绿
      applyThemeToDom(true)
    }

    // 配对：二维码链接里带 ?t=<token>，读到后落地并清掉地址栏参数
    try {
      const params = new URLSearchParams(window.location.search)
      const fromUrl = params.get('t')
      if (fromUrl) {
        apiToken.value = fromUrl
        params.delete('t')
        const qs = params.toString()
        history.replaceState({}, '', window.location.pathname + (qs ? `?${qs}` : '') + window.location.hash)
        saveSettings()
        void syncProvidersFromBackend()
      }
    } catch (e) {
      console.warn('读取配对 token 失败', e)
    }

    // 本机（电脑上打开的页面）自动取 token，手机端这个接口会被 403
    if (!apiToken.value) void bootstrapLocalToken()
  }

  /** 电脑上打开时自动拿 token；失败就静默（手机端本来就不该拿到） */
  async function bootstrapLocalToken() {
    if (!isDesktopEnv()) return
    // 页面来源是 tauri.localhost 时，相对路径打不到后端，必须用回环地址
    const base = isTauriShell() ? LOOPBACK_BACKEND : (backendUrl.value || '')
    try {
      const r = await fetch(`${base}/api/auth/bootstrap`)
      if (!r.ok) return
      const data = await r.json()
      if (data?.token) {
        apiToken.value = data.token
        if (isTauriShell()) backendUrl.value = LOOPBACK_BACKEND
        saveSettings()
        void syncProvidersFromBackend()
      }
    } catch {
      /* 后端没起或不需要配对 */
    }
  }

  return {
    darkMode,
    accent,
    backendUrl,
    apiToken,
    mode,
    providers,
    currentProvider,
    safetyLevel,
    safetyApplying,
    syncSafetyFromBackend,
    applySafetyPreset,
    autoApproveReadOnly,
    autoApproveFileOps,
    autoApproveShell,
    confirmationWindowMinutes,
    longTermMemory,
    projectMemory,
    enableFileTools,
    enableShellTools,
    enableGitTools,
    ocrFallback,
    toggleDarkMode,
    setAccent,
    updateProvider,
    applyServerProviders,
    syncProvidersFromBackend,
    apiFetch,
    saveSettings,
    loadSettings,
  }
})
