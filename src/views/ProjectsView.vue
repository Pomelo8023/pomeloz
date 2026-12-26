<template>
  <div class="projects-view">
    <header class="projects-header">
      <button class="projects-header__back" aria-label="返回" @click="goBack">
        <PomeloIcon name="chevron-left" :size="20" />
      </button>
      <div class="projects-header__titles">
        <h1 class="projects-header__title">项目</h1>
        <p class="projects-header__sub">{{ projects.length ? `${projects.length} 个本地项目` : '管理 AI 可访问的本地目录' }}</p>
      </div>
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
          v-for="(project, i) in projects"
          :key="project.id"
          class="project-card"
          :class="[`project-card--t${i % 6}`, { 'is-current': projectStore.currentProjectId === project.id }]"
          @click="openProject(project)"
        >
          <div class="project-card__icon">{{ initialOf(project.name) }}</div>
          <div class="project-card__info">
            <div class="project-card__top">
              <h3 class="project-card__name">{{ project.name }}</h3>
              <span v-if="projectStore.currentProjectId === project.id" class="project-card__badge">当前</span>
            </div>
            <p class="project-card__path">{{ project.path }}</p>
          </div>
          <div class="project-card__actions" @click.stop>
            <button
              class="project-card__del"
              title="删除项目"
              aria-label="删除项目"
              @click="removeProject(project)"
            >
              <PomeloIcon name="trash" :size="16" />
            </button>
          </div>
        </div>

        <!-- 网格末尾的添加入口：项目少时也能撑住版面 -->
        <button class="project-card-add" @click="showAddModal = true">
          <span class="project-card-add__icon"><PomeloIcon name="plus" :size="20" /></span>
          <span class="project-card-add__body">
            <span class="project-card-add__title">添加本地项目</span>
            <span class="project-card-add__desc">指定一个目录，让 AI 在里面干活</span>
          </span>
        </button>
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

    <!-- 目录浏览器弹窗：Teleport 到 body；打开时先收起「添加项目」弹窗，选完再回到添加表单 -->
    <Teleport to="body">
      <Transition name="browser-fade">
        <div v-if="browserOpen" class="browser-overlay" @click.self="closeBrowser">
          <div class="browser-modal" role="dialog" aria-modal="true" aria-label="选择目录">
            <div class="browser-modal__header">
              <span>选择目录</span>
              <button type="button" aria-label="关闭" @click="closeBrowser">✕</button>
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
      </Transition>
    </Teleport>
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

/** 项目卡首字块：取名称首个字符（英文大写），空名兜底「项」 */
function initialOf(name?: string) {
  const s = (name || '').trim()
  return s ? s.charAt(0).toUpperCase() : '项'
}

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
  if (browserOpen.value) return
  // 先收起「添加项目」弹窗，让目录选择器独占屏幕（之前两个弹窗叠在一起，目录选择器还压在下面）
  showAddModal.value = false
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

/** 关掉目录选择器：不管选没选，都回到「添加项目」表单（已填的名称/路径不会丢） */
function closeBrowser() {
  browserOpen.value = false
  showAddModal.value = true
}

function confirmBrowser() {
  if (!browserCurrent.value) {
    toast('请先进入一个目录再选择', 'error')
    return
  }
  newProject.value.path = browserCurrent.value
  if (!newProject.value.name) {
    const parts = browserCurrent.value.split(/[\\/]/)
    newProject.value.name = parts[parts.length - 1] || browserCurrent.value
  }
  browserOpen.value = false
  showAddModal.value = true
}

function goBack() {
  router.push('/')
}

onMounted(() => {
  projectStore.loadProjects()
})
</script>

<style scoped>
/* Teleport 到 body 后 z-index 在根级生效，盖过 PomeloModal */
.browser-overlay { position: fixed; top:0; left:0; right:0; bottom:0; background: rgba(0,0,0,0.5); z-index:2100; display:flex; align-items:center; justify-content:center; padding: 20px; }
.browser-fade-enter-active, .browser-fade-leave-active { transition: opacity 0.18s ease; }
.browser-fade-enter-from, .browser-fade-leave-to { opacity: 0; }
.browser-modal { background: var(--pomelo-surface); border-radius: var(--pomelo-radius-md); width:90%; max-width:400px; max-height:70vh; display:flex; flex-direction:column; }
.browser-modal__header { display:flex; justify-content:space-between; align-items:center; padding:12px 16px; border-bottom:1px solid var(--pomelo-border); font-weight:600; }
.browser-modal__path { padding:8px 16px; font-size: var(--pomelo-fs-xs); color:var(--pomelo-text-secondary); word-break:break-all; }
.browser-modal__list { flex:1; overflow-y:auto; padding:8px 0; }
.browser-item { padding:10px 16px; cursor:pointer; font-size: var(--pomelo-fs-callout); }
.browser-item:active { background:var(--pomelo-surface-high); }
.browser-empty { padding:20px; text-align:center; color:var(--pomelo-text-secondary); }
.browser-modal__footer { padding:12px 16px; border-top:1px solid var(--pomelo-border); display:flex; gap:8px; justify-content:flex-end; }
.browser-modal__footer .pomelo-btn { padding:8px 16px; font-size: var(--pomelo-fs-sm); }
.projects-view { display: flex; flex-direction: column; height: 100%; background: transparent; color: var(--pomelo-text); }
.projects-header { display: flex; align-items: center; gap: 12px; padding: 14px 20px 12px; background: transparent; border-bottom: none; }
.projects-header__back {
  width: 40px; height: 40px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  background: var(--pomelo-glass-bg); border: 1px solid var(--pomelo-glass-border); color: var(--pomelo-text);
  -webkit-backdrop-filter: blur(16px) saturate(160%); backdrop-filter: blur(16px) saturate(160%);
  cursor: pointer; border-radius: 50%; transition: var(--pomelo-transition);
}
.projects-header__back:hover { border-color: color-mix(in srgb, var(--pomelo-primary) 55%, transparent); color: var(--pomelo-primary-light); }
.projects-header__titles { flex: 1; min-width: 0; }
.projects-header__title { font-size: 22px; font-weight: 700; letter-spacing: 0.3px; margin: 0; color: var(--pomelo-text); line-height: 1.25; }
.projects-header__sub { margin: 2px 0 0; font-size: 12px; color: var(--pomelo-text-tertiary); }
.projects-content { flex: 1; overflow-y: auto; padding: 10px 20px 44px; }
.projects-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%; text-align: center; color: var(--pomelo-text-secondary); }
.projects-empty__logo { width: 76px; height: 76px; margin-bottom: 14px; opacity: 0.95; filter: drop-shadow(0 10px 24px color-mix(in srgb, var(--pomelo-primary) 35%, transparent)); }
.projects-empty h2 { font-size: 20px; margin: 0 0 8px; color: var(--pomelo-text); }
.projects-empty p { font-size: var(--pomelo-fs-callout); color: var(--pomelo-text-tertiary); margin: 0 0 20px; }
.projects-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(270px, 1fr)); gap: 12px; max-width: 980px; margin: 0 auto; align-content: start; }
.project-card {
  position: relative; display: flex; align-items: center; gap: 13px; padding: 15px 12px 15px 15px;
  background: var(--pomelo-glass-bg); border: 1px solid var(--pomelo-border); border-radius: 18px;
  -webkit-backdrop-filter: blur(16px) saturate(150%); backdrop-filter: blur(16px) saturate(150%);
  box-shadow: var(--pomelo-highlight-inset);
  cursor: pointer; overflow: hidden;
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
  -webkit-tap-highlight-color: transparent;
}
.project-card::before {
  content: ''; position: absolute; left: 0; top: 14px; bottom: 14px; width: 3px; border-radius: 0 3px 3px 0;
  background: var(--tone-b, var(--pomelo-primary)); opacity: 0; transition: opacity 0.18s ease;
}
.project-card:hover { transform: translateY(-2px); border-color: color-mix(in srgb, var(--pomelo-primary) 50%, transparent); box-shadow: 0 12px 28px rgba(0, 0, 0, 0.22), var(--pomelo-highlight-inset); }
.project-card:hover::before, .project-card.is-current::before { opacity: 1; }
.project-card.is-current { border-color: color-mix(in srgb, var(--pomelo-primary) 55%, transparent); background: linear-gradient(135deg, var(--pomelo-primary-container), transparent 60%), var(--pomelo-glass-bg); }
.project-card:active { transform: scale(0.99); }
.project-card--t0 { --tone-a: var(--pomelo-primary-light); --tone-b: var(--pomelo-primary); }
.project-card--t1 { --tone-a: #FFC24D; --tone-b: #E8902A; }
.project-card--t2 { --tone-a: #7BE3BE; --tone-b: #2FA57B; }
.project-card--t3 { --tone-a: #7CC8FF; --tone-b: #2F8FE0; }
.project-card--t4 { --tone-a: #B3A6FF; --tone-b: #7A6AE0; }
.project-card--t5 { --tone-a: #FF9DB5; --tone-b: #E0567A; }
.project-card__icon {
  flex-shrink: 0; width: 46px; height: 46px; display: flex; align-items: center; justify-content: center;
  border-radius: 14px; font-size: 20px; font-weight: 700; color: #fff; letter-spacing: 0;
  background: linear-gradient(135deg, var(--tone-a, var(--pomelo-primary-light)), var(--tone-b, var(--pomelo-primary)));
  box-shadow: 0 6px 16px color-mix(in srgb, var(--tone-b, var(--pomelo-primary)) 38%, transparent);
}
.project-card__info { flex: 1; min-width: 0; }
.project-card__top { display: flex; align-items: center; gap: 8px; min-width: 0; }
.project-card__name { font-size: 15.5px; font-weight: 600; margin: 0; color: var(--pomelo-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.project-card__badge { flex-shrink: 0; padding: 1px 8px; border-radius: 999px; background: var(--pomelo-primary-container); color: var(--pomelo-primary-light); font-size: 10.5px; font-weight: 600; }
.project-card__path { margin: 3px 0 0; font-size: 11.5px; color: var(--pomelo-text-tertiary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.project-card__actions { flex-shrink: 0; display: flex; align-items: center; }
.project-card__del { width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; border: none; border-radius: 10px; background: transparent; color: var(--pomelo-text-tertiary); cursor: pointer; transition: background 0.15s ease, color 0.15s ease; }
.project-card__del:hover { background: var(--pomelo-error-container); color: var(--pomelo-danger); }
.project-card-add {
  display: flex; align-items: center; gap: 13px; padding: 15px 15px; min-height: 78px;
  border-radius: 18px; border: 1.5px dashed color-mix(in srgb, var(--pomelo-outline) 75%, transparent);
  background: transparent; color: var(--pomelo-text-secondary); font-family: inherit;
  cursor: pointer; text-align: left;
  transition: border-color 0.18s ease, background 0.18s ease, transform 0.18s ease;
  -webkit-tap-highlight-color: transparent;
}
.project-card-add:hover {
  border-color: color-mix(in srgb, var(--pomelo-primary) 65%, transparent);
  background: var(--pomelo-primary-container);
  transform: translateY(-2px);
}
.project-card-add:active { transform: scale(0.99); }
.project-card-add__icon {
  flex-shrink: 0; width: 46px; height: 46px; display: flex; align-items: center; justify-content: center;
  border-radius: 14px; background: var(--pomelo-bg-soft); color: var(--pomelo-primary-light);
}
.project-card-add__body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.project-card-add__title { font-size: 15px; font-weight: 600; color: var(--pomelo-text); }
.project-card-add__desc { font-size: 12px; color: var(--pomelo-text-tertiary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.browser-overlay { backdrop-filter: blur(4px); }
.browser-modal { background: var(--pomelo-surface-high); border: 1px solid var(--pomelo-border); border-radius: 18px; box-shadow: var(--pomelo-shadow-lg), var(--pomelo-highlight-inset); }
@media (max-width: 640px) {
  .projects-header { padding: 12px 14px 10px; }
  .projects-content { padding: 8px 14px calc(24px + var(--pomeloz-inset-bottom, env(safe-area-inset-bottom, 0px))); }
  .projects-list { grid-template-columns: 1fr; gap: 10px; }
}
.add-project-form { padding: 8px 0; }
.setting-item { margin-bottom: 16px; }
.setting-item__label { display: block; font-size: var(--pomelo-fs-sm); font-weight: 500; color: var(--pomelo-text); margin-bottom: 6px; }
.setting-item__hint { font-size: var(--pomelo-fs-xs); color: var(--pomelo-text-secondary); margin: 8px 0 0; }
.path-input { display: flex; gap: 8px; }
.modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 20px; }
</style>
