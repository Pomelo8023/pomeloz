import { ref } from 'vue'
import { useProjectStore } from '@/stores/project'
import { useChatStore } from '@/stores/chat'
import { useSettingsStore } from '@/stores/settings'

/** 文件路径标准化：Windows/POSIX 分隔符、末尾斜杠、大小写统一 */
export function normalizeFsPath(path?: string | null): string {
  return String(path || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
}

/**
 * 全局历史对话与项目的同步：
 * - 从历史里点开别的项目的对话时，自动切到它所属项目，后续追问仍用它自己的路径
 * - 刷新/重开应用恢复上次对话时，把项目同步回来，避免页头项目与消息串台
 */
export function useChatProjectSync() {
  const chatStore = useChatStore()
  const settingsStore = useSettingsStore()
  const projectStore = useProjectStore()
  const activeChatProjectPath = ref<string | null>(null)

  function syncProjectForChat(projectPath?: string | null) {
    activeChatProjectPath.value = projectPath || null
    if (!projectPath) return
    const target = normalizeFsPath(projectPath)
    const match = projectStore.projects.find((p) => normalizeFsPath(p.path) === target)
    if (match && match.id !== projectStore.currentProjectId) {
      projectStore.switchProject(match.id)
    }
  }

  async function syncRestoredChatProject() {
    const chatId = chatStore.currentChatId
    if (!chatId) return
    try {
      const r = await settingsStore.apiFetch(`/tasks/${encodeURIComponent(chatId)}`)
      if (!r.ok) return
      const data = await r.json()
      const task = data?.task
      if (!task?.project_path) return
      // 请求期间用户可能已经切走/新建对话，别把当前项目改回去
      if (String(chatStore.currentChatId || '') !== String(chatId)) return
      syncProjectForChat(task.project_path)
    } catch {
      /* 离线时保留本地缓存，不打断页面 */
    }
  }

  function clearActiveChatProject() {
    activeChatProjectPath.value = null
  }

  return {
    activeChatProjectPath,
    syncProjectForChat,
    syncRestoredChatProject,
    clearActiveChatProject,
  }
}