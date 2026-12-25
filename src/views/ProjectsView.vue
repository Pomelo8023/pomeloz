<template>
  <div class="projects-view">
    <header class="projects-header">
      <button class="projects-header__back" @click="goBack">
        <PomeloIcon name="chevron-left" :size="20" />
      </button>
      <h1 class="projects-header__title">项目</h1>
      <PomeloButton variant="primary" size="small" @click="showAddModal = true">+ 添加</PomeloButton>
    </header>

    <div class="projects-content">
      <div v-if="projects.length === 0" class="projects-empty">
        <img src="../assets/logo.svg" alt="PomeloZ" class="projects-empty__logo" />
        <h2>还没有项目</h2>
        <p>添加一个本地项目，让 AI 帮你写代码</p>
        <PomeloButton variant="primary" @click="showAddModal = true">添加项目</PomeloButton>
      </div>

      <div v-else class="projects-list">
        <div
          v-for="project in projects"
          :key="project.id"
          class="project-card"
          @click="openProject(project)"
        >
          <div class="project-card__icon">
            <PomeloIcon name="folder" :size="24" />
          </div>
          <div class="project-card__info">
            <h3 class="project-card__name">{{ project.name }}</h3>
            <p class="project-card__path">{{ project.path }}</p>
          </div>
          <div class="project-card__actions" @click.stop>
            <PomeloButton variant="ghost" size="small" @click="removeProject(project)">删除</PomeloButton>
          </div>
        </div>
      </div>
    </div>

    <PomeloModal v-model:visible="showAddModal" title="添加项目">
      <div class="add-project-form">
        <div class="setting-item">
          <label class="setting-item__label">项目名称</label>
          <PomeloInput v-model="newProject.name" placeholder="我的项目" />
        </div>
        <div class="setting-item">
          <label class="setting-item__label">项目路径</label>
          <div class="path-input">
            <PomeloInput v-model="newProject.path" placeholder="C:\Users\...\project" />
            <PomeloButton variant="secondary" size="small" @click="browseFolder">浏览</PomeloButton>
          </div>
        </div>
        <p class="setting-item__hint">
          PomeloZ 将只能访问此目录下的文件，请确保安全
        </p>
        <div class="modal-actions">
          <PomeloButton variant="secondary" @click="showAddModal = false">取消</PomeloButton>
          <PomeloButton variant="primary" :disabled="!newProject.name || !newProject.path" @click="addProject">
            添加
          </PomeloButton>
        </div>
      </div>
    </PomeloModal>

    <!-- 目录浏览器弹窗 -->
    <div v-if="browserOpen" class="browser-overlay" @click.self="browserOpen = false">
      <div class="browser-modal">
        <div class="browser-modal__header">
          <span>选择目录</span>
          <button @click="browserOpen = false">✕</button>
        </div>
        <div class="browser-modal__path">{{ browserCurrent || '~' }}</div>
        <div class="browser-modal__list">
          <div v-if="browserParent" class="browser-item" @click="browseDir(browserParent)">📁 ..</div>
          <div v-for="d in browserDirs" :key="d.path" class="browser-item" @click="browseDir(d.path)">📁 {{ d.name }}</div>
          <div v-if="!browserDirs.length" class="browser-empty">没有子目录</div>
        </div>
        <div class="browser-modal__footer">
          <PomeloButton variant="secondary" @click="createFolder">新建文件夹</PomeloButton>
          <PomeloButton variant="primary" @click="confirmBrowser">选择此目录</PomeloButton>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import type { BrowserDirItem } from '@/types/api'
import { useRouter } from 'vue-router'
import PomeloIcon from '@/components/PomeloIcon.vue'
import PomeloButton from '@/components/ui/PomeloButton.vue'
import PomeloModal from '@/components/ui/PomeloModal.vue'
import PomeloInput from '@/components/ui/PomeloInput.vue'
import { useProjectStore } from '@/stores/project'
import { useSettingsStore } from '@/stores/settings'
import { useChatStore } from '@/stores/chat'
import { toast, confirmDialog, inputDialog } from '@/utils/dialog'

const router = useRouter()
const settingsStore = useSettingsStore()
const projectStore = useProjectStore()
const chatStore = useChatStore()
const projects = projectStore.projects
const showAddModal = ref(false)
const newProject = ref<{ name: string; path: string }>({ name: '', path: '' })

async function addProject() {
  const name = newProject.value.name.trim()
  const path = newProject.value.path.trim()
  if (!name || !path) return
  const ok = await confirmDialog(
    `确认添加项目「${name}」？\n路径：${path}\nPomeloZ 将能访问此目录下的文件，请确认路径可信。`,
    '添加项目'
  )
  if (!ok) return
  const checked = await projectStore.validateProjectPath(path)
  if (!checked.ok) {
    toast(checked.error || '项目路径校验失败', 'error')
    return
  }
  projectStore.addProject(name, checked.path || path)
  newProject.value = { name: '', path: '' }
  showAddModal.value = false
}

async function removeProject(project: { id: string; name?: string }) {
  const ok = await confirmDialog(
    `删除项目「${project.name || project.id}」？只会移除项目入口，历史对话仍会保留。`,
    '删除项目'
  )
  if (!ok) return
  const wasCurrent = projectStore.currentProjectId === project.id
  projectStore.removeProject(project.id)
  if (wasCurrent) resetChatForProjectChange()
}

function resetChatForProjectChange() {
  // 换项目后回到首页应是该项目的新对话，不能继续沿用上一个项目的消息
  chatStore.clearMessages()
  chatStore.setStreaming(false)
  chatStore.setTask(null)
}

function openProject(project: { id: string }) {
  if (projectStore.currentProjectId !== project.id) {
    projectStore.switchProject(project.id)
    resetChatForProjectChange()
  }
  router.push('/')
}

// 目录浏览器
const browserOpen = ref(false)
const browserCurrent = ref('')
const browserDirs = ref<BrowserDirItem[]>([])
const browserParent = ref('')

async function browseFolder() {
  browserOpen.value = true
  await browseDir(browserCurrent.value || newProject.value.path || '')
}
async function browseDir(path: string) {
  try {
    // 带 token：/api/browse 现在受鉴权保护，裸 fetch 会 401，目录浏览器直接空白
    const r = await settingsStore.apiFetch(`/browse?path=${encodeURIComponent(path)}`)
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    const data = await r.json()
    browserCurrent.value = data.current || path
    browserDirs.value = data.dirs || []
    browserParent.value = data.parent || ''
  } catch (e) { console.error(e) }
}

async function createFolder() {
  const name = await inputDialog('输入新文件夹名称：', '新建文件夹', '文件夹名称')
  if (!name) return
  try {
    const r = await settingsStore.apiFetch('/browse/new_folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: browserCurrent.value, name })
    })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    await browseDir(browserCurrent.value)
  } catch (e) { toast('创建失败: ' + e, 'error') }
}

function confirmBrowser() {
  newProject.value.path = browserCurrent.value
  if (!newProject.value.name) {
    const parts = browserCurrent.value.split(/[\\/]/)
    newProject.value.name = parts[parts.length - 1] || browserCurrent.value
  }
  browserOpen.value = false
}

function goBack() {
  router.push('/')
}

onMounted(() => {
  projectStore.loadProjects()
})
</script>

<style scoped>
.browser-overlay { position: fixed; top:0; left:0; right:0; bottom:0; background: rgba(0,0,0,0.5); z-index:2000; display:flex; align-items:center; justify-content:center; }
.browser-modal { background: var(--pomelo-surface); border-radius: var(--pomelo-radius-md); width:90%; max-width:400px; max-height:70vh; display:flex; flex-direction:column; }
.browser-modal__header { display:flex; justify-content:space-between; align-items:center; padding:12px 16px; border-bottom:1px solid var(--pomelo-border); font-weight:600; }
.browser-modal__path { padding:8px 16px; font-size: var(--pomelo-fs-xs); color:var(--pomelo-text-secondary); word-break:break-all; }
.browser-modal__list { flex:1; overflow-y:auto; padding:8px 0; }
.browser-item { padding:10px 16px; cursor:pointer; font-size: var(--pomelo-fs-callout); }
.browser-item:active { background:var(--pomelo-surface-high); }
.browser-empty { padding:20px; text-align:center; color:var(--pomelo-text-secondary); }
.browser-modal__footer { padding:12px 16px; border-top:1px solid var(--pomelo-border); display:flex; gap:8px; justify-content:flex-end; }
.browser-modal__footer .pomelo-btn { padding:8px 16px; font-size: var(--pomelo-fs-sm); }
.projects-view { display: flex; flex-direction: column; height: 100%; background: var(--pomelo-bg); }
.projects-header { display: flex; align-items: center; gap:12px; padding: 12px 16px; background: var(--pomelo-surface); border-bottom: 1px solid var(--pomelo-border); }
.projects-header__back {
  width: 40px; height: 40px; display: flex; align-items: center; justify-content: center;
  background: var(--pomelo-surface-high); border: none; color: var(--pomelo-text);
  cursor: pointer; border-radius: 50%;
}
.projects-header__title { font-size: 16px; font-weight: 600; margin: 0; color: var(--pomelo-text); }
.projects-content { flex: 1; overflow-y: auto; padding: 16px; }
.projects-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%; text-align: center; color: var(--pomelo-text-secondary); }
.projects-empty__logo { width: 64px; height: 64px; margin-bottom: 16px; opacity: 0.6; }
.projects-empty h2 { font-size: 18px; margin: 0 0 8px; color: var(--pomelo-text); }
.projects-empty p { font-size: var(--pomelo-fs-callout); margin: 0 0 20px; }
.projects-list { display: flex; flex-direction: column; gap: 10px; max-width: 600px; margin: 0 auto; }
.project-card { display: flex; align-items: center; gap: 12px; padding: 14px 16px; background: var(--pomelo-surface); border: 1px solid var(--pomelo-border); border-radius: var(--pomelo-radius-md); cursor: pointer; transition: all 0.2s; }
.project-card:hover { border-color: var(--pomelo-primary); box-shadow: 0 2px 8px rgba(138,174,60,0.15); }
.project-card__icon { font-size: 28px; }
.project-card__info { flex: 1; min-width: 0; }
.project-card__name { font-size: var(--pomelo-fs-base); font-weight: 600; margin: 0 0 2px; color: var(--pomelo-text); }
.project-card__path { font-size: var(--pomelo-fs-xs); color: var(--pomelo-text-secondary); margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.add-project-form { padding: 8px 0; }
.setting-item { margin-bottom: 16px; }
.setting-item__label { display: block; font-size: var(--pomelo-fs-sm); font-weight: 500; color: var(--pomelo-text); margin-bottom: 6px; }
.setting-item__hint { font-size: var(--pomelo-fs-xs); color: var(--pomelo-text-secondary); margin: 8px 0 0; }
.path-input { display: flex; gap: 8px; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 20px; }
</style>
