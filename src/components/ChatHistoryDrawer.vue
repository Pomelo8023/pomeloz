<template>
  <!-- 遮罩层 -->
  <div v-if="visible" class="drawer-mask" @click="close"></div>

  <!-- 侧边栏 -->
  <div v-if="visible" class="drawer">
    <!-- 顶部搜索 -->
    <div class="drawer-header">
      <div class="drawer-search">
        <PomeloIcon class="drawer-search__icon" name="search" :size="18" />
        <input
          v-model="searchQuery"
          class="drawer-search__input"
          placeholder="搜索对话标题或项目..."
        />
      </div>
      <button class="drawer-close" title="关闭" @click="close">
        <PomeloIcon name="x" :size="20" />
      </button>
    </div>

    <!-- 新建对话按钮 -->
    <div class="drawer-new">
      <div class="drawer-new__buttons">
        <button class="new-chat-btn" @click="createNewChat">
          <PomeloIcon name="chat-new" :size="18" />
          新建对话
        </button>
        <button v-if="chats.length > 0" class="clear-all-btn" @click="clearAllChats">
          <PomeloIcon name="trash" :size="16" />
          清空全部
        </button>
      </div>
    </div>

    <!-- 对话列表 -->
    <div class="drawer-list">
      <!-- 加载状态 -->
      <div v-if="loading" class="drawer-loading">
        <div class="loading-spinner"></div>
        <p>加载对话记录...</p>
      </div>

      <!-- 错误状态 -->
      <div v-else-if="loadError" class="drawer-error">
        <PomeloIcon name="alert" :size="32" />
        <p>加载失败</p>
        <p class="error-detail">{{ loadError }}</p>
        <button class="retry-btn" @click="loadChats">重试</button>
      </div>

      <!-- 对话列表 -->
      <div v-else>
        <div v-for="group in filteredGroups" :key="group.label" class="chat-group">
          <p class="chat-group__label" :class="{ 'chat-group__label--alert': group.alert }">
            <span v-if="group.alert" class="chat-group__pulse" aria-hidden="true"></span>
            {{ group.label }}
            <span v-if="group.alert" class="chat-group__count">{{ group.chats.length }}</span>
          </p>
          <div
            v-for="chat in group.chats"
            :key="chat.id"
            class="chat-item"
            :class="{ active: chat.id === currentChatId }"
            @click="selectChat(chat)"
          >
            <div class="chat-item__body">
              <span class="chat-item__title">
                <span v-if="chat.needsYou" class="chat-item__dot" aria-hidden="true"></span>
                {{ chat.title }}
              </span>
              <span class="chat-item__meta">
                <span v-if="chat.needsYou" class="chat-item__badge">{{ chat.needsYouKind === 'question' ? '等你选择' : '等你批准' }}</span>
                <span v-else-if="chat.running" class="chat-item__badge chat-item__badge--running">进行中</span>
                <span v-else-if="chat.interrupted" class="chat-item__badge chat-item__badge--interrupted">已中断</span>
                {{ chat.meta }}
              </span>
            </div>
            <button
              class="chat-item__more"
              @click.stop="showMenu(chat, $event)"
            >
              <PomeloIcon name="more-v" :size="16" />
            </button>
          </div>
        </div>

        <div v-if="filteredGroups.length === 0" class="drawer-empty">
          <p>暂无对话记录</p>
        </div>
      </div>
    </div>

    <!-- 底部用户信息 -->
    <div class="drawer-footer">
      <div class="user-info">
        <div class="user-info__avatar">
          <img src="@/assets/logo.svg" alt="avatar" />
        </div>
        <span class="user-info__name">Pomelo</span>
      </div>
      <button class="user-info__more" @click="goSettings">
        <PomeloIcon name="more-h" :size="18" />
      </button>
    </div>

    <!-- 操作菜单 -->
    <Transition name="fade">
      <div v-if="menuVisible" class="chat-menu" :style="menuStyle">
        <button class="chat-menu__item" @click="handleRename">
          <PomeloIcon name="pencil" :size="16" />
          重命名
        </button>
        <button class="chat-menu__item chat-menu__item--danger" @click="handleDelete">
          <PomeloIcon name="trash" :size="16" />
          删除
        </button>
      </div>
    </Transition>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { errorMessage } from '@/utils/error'
import { useRouter } from 'vue-router'
import PomeloIcon from '@/components/PomeloIcon.vue'
import { useSettingsStore } from '@/stores/settings'
import { confirmDialog, inputDialog, toast } from '@/utils/dialog'

interface ChatItem {
  id: string
  title: string
  timestamp: number
  group: string
  meta: string
  status?: string
  /** 这条会话挂着一个等我批准/选择的请求 */
  needsYou?: boolean
  /** 等我的原因：审批或选项提问 */
  needsYouKind?: 'approval' | 'question'
  /** 正在跑 */
  running?: boolean
  /** 进程重启导致中断的旧任务 */
  interrupted?: boolean
  /** 对话所属项目路径，跨项目打开时用来同步当前项目 */
  projectPath?: string
}

const props = defineProps<{
  visible: boolean
  currentChatId?: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'select', chat: ChatItem): void
  (e: 'new'): void
  (e: 'renamed', payload: { id: string; title: string }): void
}>()

const router = useRouter()
const settingsStore = useSettingsStore()
const searchQuery = ref('')
const menuVisible = ref(false)
const menuStyle = ref({ top: '0px', left: '0px' })
const selectedChat = ref<ChatItem | null>(null)
const loading = ref(false)
const loadError = ref('')

// 对话数据（从后端加载）
const chats = ref<ChatItem[]>([])

// 根据时间戳分组
function getGroup(timestamp: number): string {
  const now = new Date()
  const date = new Date(timestamp * 1000)
  const diffDays = Math.floor((now.getTime() - date.getTime()) / (1000 * 60 * 60 * 24))

  if (diffDays === 0) return 'today'
  if (diffDays === 1) return 'yesterday'
  if (diffDays <= 7) return 'week'
  return 'earlier'
}

// 时间显示：今天只给时分，今年给月日，跨年带年份
function formatTime(ts: number): string {
  const d = new Date(ts * 1000)
  if (isNaN(d.getTime())) return ''
  const now = new Date()
  const hm = `${d.getHours()}:${String(d.getMinutes()).padStart(2, '0')}`
  const sameDay = d.toDateString() === now.toDateString()
  if (sameDay) return hm
  if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日`
  return `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`
}

// 把后端「待我处理」列表（审批 + 选项提问）整理成 task_id → 类型
function pendingKindMap(items: Array<{ task_id?: string; kind?: string }>): Map<string, 'approval' | 'question'> {
  const map = new Map<string, 'approval' | 'question'>()
  for (const item of items) {
    const tid = item?.task_id
    if (!tid) continue
    if (!map.has(tid)) map.set(tid, item?.kind === 'question' ? 'question' : 'approval')
  }
  return map
}

// 历史对话全局共享，不按当前项目切割：所有项目的对话都要能在这里看到。
// 只排除我们跑自动化评测用的隔离副本，避免测试任务混进用户历史。
const EVAL_SANDBOX_RE = /[\\/]PomeloZ_eval(?:_copy\d*)?([\\/]|$)/i
function isHiddenEvalTask(task: { project_path?: string | null }): boolean {
  return EVAL_SANDBOX_RE.test(String(task?.project_path || ''))
}

// 加载对话列表
async function loadChats() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await settingsStore.apiFetch('/tasks')
    if (!response.ok) {
      // 401 别只丢个 HTTP 码：多数是这部手机还没和电脑配对
      if (response.status === 401) {
        loadError.value = '还没和电脑配对，请到「设置 → 连接手机」完成配对'
        return
      }
      throw new Error(`HTTP ${response.status}: ${response.statusText}`)
    }
    const data = await response.json()
    const tasks: Array<{ id: string; updated_at?: number; created_at?: number; project_path?: string; title?: string; status?: string }> = (data.tasks || []).filter((task: { project_path?: string | null }) => !isHiddenEvalTask(task))

    // 顺手问一下后端：现在有几件事在等我批准/选择
    let pendingMap = new Map<string, 'approval' | 'question'>()
    try {
      const ap = await settingsStore.apiFetch('/approvals/pending')
      if (ap.ok) {
        const apData = await ap.json()
        pendingMap = pendingKindMap(apData.approvals || [])
      }
    } catch {
      // 拿不到就当没有，不影响列表本身
    }

    chats.value = tasks.map((task) => {
      const ts = task.updated_at || task.created_at || Date.now() / 1000
      // 副标题：时间 + 项目名，方便在一堆"看看/帮我看看"里认人
      const folder = String(task.project_path || '').split(/[\\/]/).filter(Boolean).pop() || ''
      const meta = [formatTime(ts), folder].filter(Boolean).join(' · ')
      return {
        id: task.id,
        title: task.title || '未命名对话',
        timestamp: ts,
        group: getGroup(ts),
        meta,
        status: task.status,
        needsYou: pendingMap.has(task.id),
        needsYouKind: pendingMap.get(task.id),
        running: task.status === 'running',
        interrupted: task.status === 'interrupted',
        projectPath: task.project_path || '',
      }
    }).sort((a, b) => b.timestamp - a.timestamp)
  } catch (e) {
    console.error('[ChatHistory] 加载对话列表失败:', e)
    loadError.value = errorMessage(e, '未知错误')
  } finally {
    loading.value = false
  }
}

// 删除对话
async function deleteChat(chat: ChatItem) {
  try {
    const r = await settingsStore.apiFetch(`/tasks/${chat.id}`, { method: 'DELETE' })
    if (!r.ok && r.status !== 404) throw new Error(`HTTP ${r.status}`)
    chats.value = chats.value.filter(c => c.id !== chat.id)
    // 删掉的正是当前对话：开一个新的，别让界面停在一条已删除的会话上
    if (props.currentChatId === chat.id) emit('new')
  } catch (e) {
    console.error('删除对话失败:', e)
    toast('删除失败，请稍后重试', 'error')
  }
  menuVisible.value = false
}

async function clearAllChats() {
  if (!await confirmDialog('确定要删除全部对话吗？此操作不可恢复，所有项目的对话都会删除。', '删除全部对话')) return
  const results = await Promise.allSettled(
    chats.value.map(chat => settingsStore.apiFetch(`/tasks/${chat.id}`, { method: 'DELETE' }))
  )
  const failed = results.filter(r => r.status === 'rejected' || !r.value.ok).length
  if (failed) {
    // 后端还有没删掉的，不能假装清空成功；重新拉一次保留真实剩余项
    await loadChats()
    toast(`有 ${failed} 条对话删除失败，已刷新列表`, 'error')
    return
  }
  chats.value = []
  // 以前这里 window.location.reload()，在桌面端等于整页重载回首页。
  // 现在只通知父组件开一个新对话即可。
  emit('new')
}

// 重命名对话
async function renameChat(chat: ChatItem, newTitle: string) {
  try {
    const r = await settingsStore.apiFetch(`/tasks/${chat.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: newTitle }),
    })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    const idx = chats.value.findIndex(c => c.id === chat.id)
    if (idx !== -1) chats.value[idx].title = newTitle
    emit('renamed', { id: chat.id, title: newTitle })
  } catch (e) {
    console.error('重命名对话失败:', e)
    toast('重命名失败，请稍后重试', 'error')
  }
  menuVisible.value = false
}

// 过滤后的分组：先"等我"、再"在跑"、最后按时间
const filteredGroups = computed(() => {
  const query = searchQuery.value.toLowerCase()
  const filtered = query
    ? chats.value.filter(c =>
        c.title.toLowerCase().includes(query) ||
        c.meta.toLowerCase().includes(query)
      )
    : chats.value

  const needsYou = filtered.filter(c => c.needsYou)
  const running = filtered.filter(c => c.running && !c.needsYou)

  const groups = [
    { label: '待我处理', key: 'needsYou', chats: needsYou, alert: true },
    { label: '进行中', key: 'running', chats: running, alert: false },
    { label: '今天', key: 'today', chats: [] as ChatItem[], alert: false },
    { label: '昨天', key: 'yesterday', chats: [] as ChatItem[], alert: false },
    { label: '7 天内', key: 'week', chats: [] as ChatItem[], alert: false },
    { label: '更早', key: 'earlier', chats: [] as ChatItem[], alert: false },
  ]

  // 已经在上面单独列出的，不要在时间分组里重复出现
  filtered
    .filter(c => !c.needsYou && !c.running)
    .forEach(chat => {
      const group = groups.find(g => g.key === chat.group)
      if (group) group.chats.push(chat)
    })

  return groups.filter(g => g.chats.length > 0)
})


// 组件挂载时加载对话列表
onMounted(() => {
  loadChats()
})

// 抽屉打开时重新加载对话列表（确保每次打开都是最新的）
watch(() => props.visible, (newVal) => {
  if (newVal) {
    loadChats()
    startPolling()
  } else {
    stopPolling()
  }
})

// 抽屉开着的时候顺手轮询一下"有没有新的事等我"，不用关掉再开才发现
let pollTimer: ReturnType<typeof setInterval> | null = null
function startPolling() {
  stopPolling()
  pollTimer = setInterval(async () => {
    try {
      const ap = await settingsStore.apiFetch('/approvals/pending')
      if (!ap.ok) return
      const d = await ap.json()
      const map = pendingKindMap(d.approvals || [])
      chats.value = chats.value.map(c => ({
        ...c,
        needsYou: map.has(c.id),
        needsYouKind: map.get(c.id),
      }))
    } catch {
      /* 轮询失败不打扰用户 */
    }
  }, 6000)
}
function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function close() {
  emit('close')
}

function selectChat(chat: ChatItem) {
  emit('select', chat)
  close()
}

function createNewChat() {
  emit('new')
  close()
}

function showMenu(chat: ChatItem, event: MouseEvent) {
  selectedChat.value = chat
  const target = event.currentTarget as HTMLElement
  const rect = target.getBoundingClientRect()
  menuStyle.value = {
    top: `${rect.bottom + 8}px`,
    left: `${rect.left - 100}px`,
  }
  menuVisible.value = true
}

async function handleRename() {
  const chat = selectedChat.value
  menuVisible.value = false
  if (!chat) return
  // 原生 window.prompt 在 Tauri/部分 WebView 里不可靠，且和项目自定义弹窗风格不一致
  const newTitle = await inputDialog('输入新的对话名称', '重命名对话', chat.title)
  if (newTitle && newTitle !== chat.title) {
    renameChat(chat, newTitle)
  }
}

function handleDelete() {
  if (selectedChat.value) {
    deleteChat(selectedChat.value)
  }
  menuVisible.value = false
}

function goSettings() {
  close()
  router.push('/settings')
}

// 点击其他地方关闭菜单
if (typeof window !== 'undefined') {
  document.addEventListener('click', () => {
    menuVisible.value = false
  })
}
</script>

<style scoped>
/* ========== 聊天记录侧边栏 - 对标豆包 ========== */

.drawer-mask {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  /* 必须低于抽屉本体，否则遮罩会盖在列表上，点哪都变成"关闭" */
  z-index: var(--pomelo-z-overlay);
}

.drawer {
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  width: 280px;
  max-width: 80vw;
  background: var(--pomelo-surface-low);
  z-index: var(--pomelo-z-modal);
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--pomelo-border);
  box-shadow: 2px 0 12px rgba(0, 0, 0, 0.15);
}

/* 过渡动画 */
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s ease;
}
.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}

.slide-enter-active,
.slide-leave-active {
  transition: transform 0.25s cubic-bezier(0.4, 0, 0.2, 1);
}
.slide-enter-from,
.slide-leave-to {
  transform: translateX(-100%);
}

/* 顶部搜索 */
.drawer-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--pomelo-border);
}

/* 手机上唯一可靠的关闭口：遮罩区域太窄，不能只靠点外面 */
.drawer-close {
  width: 36px;
  height: 36px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: var(--pomelo-radius-sm);
  background: var(--pomelo-surface-high);
  color: var(--pomelo-text-secondary);
  cursor: pointer;
}
.drawer-close:active {
  background: var(--pomelo-surface-highest);
  color: var(--pomelo-text);
}

.drawer-search {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--pomelo-surface-high);
  border-radius: var(--pomelo-radius-lg);
  border: 1px solid var(--pomelo-border);
}

.drawer-search__icon {
  color: var(--pomelo-text-tertiary);
  flex-shrink: 0;
}

.drawer-search__input {
  flex: 1;
  border: none;
  background: transparent;
  color: var(--pomelo-text);
  font-size: var(--pomelo-fs-callout);
  outline: none;
}

.drawer-search__input::placeholder {
  color: var(--pomelo-text-tertiary);
}

/* 新建对话 */
.drawer-new {
  padding: 10px 14px;
}

.new-chat-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 10px;
  background: var(--pomelo-primary-container);
  border: 1px solid var(--pomelo-primary);
  border-radius: var(--pomelo-radius-lg);
  font-size: var(--pomelo-fs-callout);
  font-weight: 500;
  color: var(--pomelo-primary);
  cursor: pointer;
  transition: var(--pomelo-transition);
}

.new-chat-btn:hover {
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
}

/* 清空全部：不该和新建成一样重，误触一次全没了，降级成一行小字 */
.clear-all-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 6px;
  margin-top: 6px;
  background: transparent;
  border: none;
  border-radius: var(--pomelo-radius-sm);
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  cursor: pointer;
  transition: var(--pomelo-transition);
}
.clear-all-btn:hover,
.clear-all-btn:active {
  background: rgba(239, 68, 68, 0.08);
  color: #ef4444;
}
.clear-all-btn svg { flex-shrink: 0; }

/* 对话列表 */
.drawer-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px 10px;
}

.chat-group {
  margin-bottom: 16px;
}

.chat-group__label {
  font-size: var(--pomelo-fs-xs);
  font-weight: 500;
  color: var(--pomelo-text-tertiary);
  margin: 0 0 6px 8px;
  display: flex;
  align-items: center;
  gap: 6px;
}

/* "待我处理"是列表里唯一需要抢注意力的东西 */
.chat-group__label--alert {
  color: var(--pomelo-primary);
}

.chat-group__pulse {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--pomelo-primary);
  box-shadow: 0 0 0 0 var(--pomelo-primary);
  animation: drawer-pulse 1.8s ease-out infinite;
}

@keyframes drawer-pulse {
  0% { box-shadow: 0 0 0 0 rgba(255, 176, 32, 0.5); }
  70% { box-shadow: 0 0 0 6px rgba(255, 176, 32, 0); }
  100% { box-shadow: 0 0 0 0 rgba(255, 176, 32, 0); }
}

.chat-group__count {
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  border-radius: var(--pomelo-radius-full);
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
  font-size: 10px;
  line-height: 16px;
  text-align: center;
}

.chat-item__title {
  display: block;
}

.chat-item__dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  margin-right: 6px;
  vertical-align: middle;
  border-radius: 50%;
  background: var(--pomelo-primary);
}

.chat-item__badge {
  display: inline-block;
  margin-right: 6px;
  padding: 0 5px;
  border-radius: var(--pomelo-radius-sm);
  background: var(--pomelo-primary-container);
  color: var(--pomelo-primary);
  font-size: 10px;
  line-height: 15px;
}

.chat-item__badge--running {
  background: var(--pomelo-surface-high);
  color: var(--pomelo-text-secondary);
}

/* 中断是既成事实，不是"进行中"，用更淡的底色，别抢眼 */
.chat-item__badge--interrupted {
  background: transparent;
  color: var(--pomelo-text-tertiary, var(--pomelo-text-secondary));
  border: 1px solid var(--pomelo-border);
}

.chat-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  border-radius: var(--pomelo-radius-md);
  cursor: pointer;
  transition: var(--pomelo-transition);
  margin-bottom: 2px;
}

.chat-item:hover {
  background: var(--pomelo-surface-high);
}

.chat-item.active {
  background: var(--pomelo-surface-highest);
}

.chat-item__body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.chat-item__title {
  font-size: var(--pomelo-fs-callout);
  color: var(--pomelo-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-item__meta {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-item__more {
  width: 28px;
  height: 28px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: none;
  color: var(--pomelo-text-tertiary);
  cursor: pointer;
  border-radius: var(--pomelo-radius-sm);
  opacity: 0;
  transition: var(--pomelo-transition);
  flex-shrink: 0;
}

.chat-item:hover .chat-item__more {
  opacity: 1;
}

/* 触屏没有 hover：更多按钮必须常显，否则手机上根本叫不出重命名/删除 */
@media (hover: none) {
  .chat-item__more {
    opacity: 1;
    width: 36px;
    height: 36px;
  }
  .chat-item {
    padding: 12px;
  }
}

.chat-item__more:hover {
  background: var(--pomelo-surface-highest);
  color: var(--pomelo-text);
}

.drawer-empty {
  text-align: center;
  padding: 40px 20px;
  color: var(--pomelo-text-tertiary);
  font-size: var(--pomelo-fs-callout);
}

/* 底部用户信息 */
.drawer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-top: 1px solid var(--pomelo-border);
}

.user-info {
  display: flex;
  align-items: center;
  gap: 10px;
}

.user-info__avatar {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: var(--pomelo-surface-high);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.user-info__avatar img {
  width: 24px;
  height: 24px;
}

.user-info__name {
  font-size: var(--pomelo-fs-callout);
  font-weight: 500;
  color: var(--pomelo-text);
}

.user-info__more {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: none;
  color: var(--pomelo-text-tertiary);
  cursor: pointer;
  border-radius: var(--pomelo-radius-full);
  transition: var(--pomelo-transition);
}

.user-info__more:hover {
  background: var(--pomelo-surface-high);
  color: var(--pomelo-text);
}

/* 操作菜单 */
.chat-menu {
  position: fixed;
  z-index: var(--pomelo-z-toast);
  background: var(--pomelo-surface-highest);
  border-radius: var(--pomelo-radius-md);
  border: 1px solid var(--pomelo-border);
  box-shadow: var(--pomelo-shadow-lg);
  overflow: hidden;
  min-width: 120px;
}

.chat-menu__item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 10px 14px;
  background: transparent;
  border: none;
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text);
  cursor: pointer;
  transition: var(--pomelo-transition);
  text-align: left;
}

.chat-menu__item:hover {
  background: var(--pomelo-surface-high);
}

.chat-menu__item--danger {
  color: var(--pomelo-error);
}

.chat-menu__item--danger:hover {
  background: var(--pomelo-error-container);
}

/* 加载状态 */
.drawer-loading {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 60px 20px;
  gap: 12px;
  color: var(--pomelo-text-tertiary);
}

.loading-spinner {
  width: 32px;
  height: 32px;
  border: 3px solid var(--pomelo-border);
  border-top-color: var(--pomelo-primary);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.drawer-loading p {
  font-size: var(--pomelo-fs-callout);
}

/* 错误状态 */
.drawer-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px 20px;
  gap: 12px;
  color: var(--pomelo-text-tertiary);
  text-align: center;
}

.drawer-error p {
  font-size: var(--pomelo-fs-callout);
  margin: 0;
}

.drawer-error .error-detail {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-error);
  word-break: break-all;
  max-width: 100%;
}

.retry-btn {
  margin-top: 8px;
  padding: 8px 20px;
  background: var(--pomelo-primary);
  color: white;
  border: none;
  border-radius: var(--pomelo-radius-md);
  font-size: var(--pomelo-fs-callout);
  cursor: pointer;
  transition: opacity 0.2s;
}

.retry-btn:hover {
  opacity: 0.9;
}

.retry-btn:active {
  transform: scale(0.95);
}
</style>
