import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useSettingsStore } from './settings'

export interface Project {
  id: string
  name: string
  path: string
  createdAt: number
  lastOpened: number
}

export const useProjectStore = defineStore('project', () => {
  // 项目列表的真实来源是后端 data_dir/projects.json；
  // 这里只是内存态，localStorage 留一份当离线缓存
  const projects = ref<Project[]>([])
  const currentProjectId = ref<string>('')

  const currentProject = ref<Project | null>(projects.value.find(p => p.id === currentProjectId.value) || null)

  function addProject(name: string, path: string) {
    const newProject: Project = {
      id: Date.now().toString(),
      name,
      path,
      createdAt: Date.now(),
      lastOpened: Date.now(),
    }
    projects.value.push(newProject)
    saveProjects()
    return newProject
  }

  /** 新增项目前让后端校验：路径必须存在、是目录、且落在允许的项目根目录内 */
  async function validateProjectPath(path: string): Promise<{ ok: boolean; path?: string; error?: string }> {
    const settingsStore = useSettingsStore()
    try {
      const r = await settingsStore.apiFetch('/projects/validate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
      })
      const d = await r.json().catch(() => ({}))
      if (!r.ok) return { ok: false, error: d?.error || d?.detail || '项目路径校验失败' }
      return { ok: true, path: d?.path || path }
    } catch {
      return { ok: false, error: '无法连接后端校验目录，请稍后重试' }
    }
  }

  function removeProject(id: string) {
    const index = projects.value.findIndex(p => p.id === id)
    if (index !== -1) {
      projects.value.splice(index, 1)
      if (currentProjectId.value === id) {
        currentProjectId.value = projects.value[0]?.id || ''
        currentProject.value = projects.value[0] || null
      }
      saveProjects()
    }
  }

  function switchProject(id: string) {
    const project = projects.value.find(p => p.id === id)
    if (project) {
      currentProjectId.value = id
      currentProject.value = project
      project.lastOpened = Date.now()
      saveProjects()
    }
  }

  let saveTimer: ReturnType<typeof setTimeout> | null = null

  function saveProjects() {
    // 本地缓存（断网/后端没起时还能看到列表）
    try {
      localStorage.setItem('pomeloz-projects', JSON.stringify({
        projects: projects.value,
        currentProjectId: currentProjectId.value,
      }))
    } catch { /* 存不下就算了，真数据在后端 */ }

    if (saveTimer) clearTimeout(saveTimer)
    saveTimer = setTimeout(() => {
      const settingsStore = useSettingsStore()
      settingsStore.apiFetch('/projects', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          projects: projects.value,
          current_project_id: currentProjectId.value,
        }),
      }).then(async r => {
        if (!r.ok) {
          const d = await r.json().catch(() => ({}))
          console.warn('[PomeloZ] 后端拒绝了项目列表修改:', d?.error || d?.detail || r.status)
          // 后端有根目录白名单等强校验：被拒时拉回后端的真实列表，避免界面和后端不一致
          await loadProjects()
        }
      }).catch(e => console.warn('[PomeloZ] 项目列表写后端失败', e))
    }, 400)
  }

  function applyProjects(list: Project[], currentId?: string) {
    projects.value = list
    const id = currentId || list[0]?.id || ''
    currentProjectId.value = id
    currentProject.value = list.find(p => p.id === id) || list[0] || null
  }

  function readLocalCache(): { projects: Project[]; currentProjectId: string } | null {
    try {
      const saved = localStorage.getItem('pomeloz-projects')
      if (!saved) return null
      const data = JSON.parse(saved)
      if (!Array.isArray(data?.projects)) return null
      return { projects: data.projects, currentProjectId: data.currentProjectId || '' }
    } catch {
      return null
    }
  }

  async function loadProjects() {
    const settingsStore = useSettingsStore()
    try {
      const r = await settingsStore.apiFetch('/projects')
      if (r.ok) {
        const data = await r.json()
        const list: Project[] = Array.isArray(data?.projects) ? data.projects : []
        if (list.length > 0) {
          applyProjects(list, data.current_project_id)
          return
        }
      }
    } catch (e) {
      console.warn('[PomeloZ] 从后端读项目列表失败，用本地缓存', e)
    }

    // 后端还没有数据：用本地缓存兜底，并把它推上去（老用户升级迁移）
    const cached = readLocalCache()
    if (cached && cached.projects.length > 0) {
      applyProjects(cached.projects, cached.currentProjectId)
      saveProjects()
      return
    }
    applyProjects([])
  }

  return {
    projects,
    currentProjectId,
    currentProject,
    addProject,
    validateProjectPath,
    removeProject,
    switchProject,
    saveProjects,
    loadProjects,
  }
})
