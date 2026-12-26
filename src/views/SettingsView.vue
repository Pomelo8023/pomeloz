<template>
  <div class="settings-view">
    <!-- 设置主页 - 列表 -->
    <template v-if="currentPage === 'main'">
      <header class="settings-header">
        <button class="settings-header__back" @click="goBack">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">设置</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <!-- 外观分组：深色模式 + 主题色（默认柚子绿，可切换） -->
        <p class="settings-group__label">外观</p>
        <div class="settings-card">
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">深色模式</span>
              <span class="settings-item__subtitle">跟随系统或手动切换</span>
            </div>
            <label class="switch">
              <input type="checkbox" :checked="settingsStore.darkMode" @change="settingsStore.toggleDarkMode()" />
              <span class="slider"></span>
            </label>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">主题色</span>
              <span class="settings-item__subtitle">当前：{{ accentLabel }} · 点一下立即换色</span>
            </div>
          </div>
          <div class="accent-picker" role="radiogroup" aria-label="主题色">
            <button
              v-for="a in ACCENTS"
              :key="a.id"
              type="button"
              role="radio"
              class="accent-swatch"
              :class="{ 'is-active': settingsStore.accent === a.id }"
              :aria-checked="settingsStore.accent === a.id"
              :title="a.desc"
              @click="settingsStore.setAccent(a.id)"
            >
              <span class="accent-swatch__dot" :style="{ background: a.color }">
                <PomeloIcon v-if="settingsStore.accent === a.id" name="check" :size="15" />
              </span>
              <span class="accent-swatch__name">{{ a.label }}</span>
            </button>
          </div>
        </div>

        <!-- 模型分组 -->
        <p class="settings-group__label">模型</p>
        <div class="settings-card">
          <div class="settings-item" @click="currentPage = 'model'">
            <div class="settings-item__info">
              <span class="settings-item__title">模型配置</span>
              <span class="settings-item__subtitle">调整 Agnes / GLM / DeepSeek 接入</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item" @click="currentPage = 'memory'">
            <div class="settings-item__info">
              <span class="settings-item__title">记忆</span>
              <span class="settings-item__subtitle">管理持久化的记忆与偏好</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
        </div>

        <!-- Agent 分组 -->
        <p class="settings-group__label">Agent</p>
        <div class="settings-card">
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">后端模式</span>
              <span class="settings-item__subtitle">{{ agentStatus.agent_backend === "cli" ? "外部 CLI" : "内置 ReAct" }}</span>
            </div>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">Relay 远程连接</span>
              <span class="settings-item__subtitle">{{ agentStatus.relay_enabled ? "已启用: " + agentStatus.agent_id : "未启用（仅同WiFi）" }}</span>
            </div>
          </div>
        </div>

        <!-- 通用分组 -->
        <p class="settings-group__label">通用</p>
        <div class="settings-card">
          <div class="settings-item" @click="showConnectQR = !showConnectQR">
            <div class="settings-item__info">
              <span class="settings-item__title">手机连接</span>
              <span class="settings-item__subtitle">{{ connectUrl }}</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" :style="{transform: showConnectQR ? 'rotate(90deg)' : ''}" />
          </div>
          <div v-if="showConnectQR" class="settings-qr-inline">
            <img :src="qrSrc" class="settings-qr-inline__img" alt="二维码" />
            <p class="settings-qr-inline__hint">手机浏览器扫码连接</p>
            <p v-if="pairCode" class="settings-qr-inline__code">
              或输配对码 <b>{{ pairCode }}</b>
              <span v-if="pairCodeTtl"> · {{ Math.ceil(pairCodeTtl / 60) }} 分钟内有效</span>
            </p>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item" @click="currentPage = 'backend'">
            <div class="settings-item__info">
              <span class="settings-item__title">后端连接</span>
              <span class="settings-item__subtitle">{{ settingsStore.backendUrl }}</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
        </div>

        <!-- 工具分组 -->
        <p class="settings-group__label">工具</p>
        <div class="settings-card">
          <div class="settings-item" @click="currentPage = 'projects'">
            <div class="settings-item__info">
              <span class="settings-item__title">项目管理</span>
              <span class="settings-item__subtitle">{{ projectStore.projects.length }} 个项目 · 当前: {{ projectStore.currentProject?.name || '无' }}</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item" @click="currentPage = 'tools'">
            <div class="settings-item__info">
              <span class="settings-item__title">内置工具</span>
              <span class="settings-item__subtitle">管理文件 / Shell / Git 工具</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item" @click="currentPage = 'custom_tools'">
            <div class="settings-item__info">
              <span class="settings-item__title">自定义工具</span>
              <span class="settings-item__subtitle">写 Python 代码扩展 AI 能力</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item" @click="currentPage = 'prompt'">
            <div class="settings-item__info">
              <span class="settings-item__title">系统提示词</span>
              <span class="settings-item__subtitle">自定义 AI 的行为指令</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
        </div>

        <!-- 安全分组 -->
        <p class="settings-group__label">安全</p>
        <div class="settings-card">
          <div class="settings-item" @click="openSafetyPage">
            <div class="settings-item__info">
              <span class="settings-item__title">安全设置</span>
              <span class="settings-item__subtitle">{{ safetyLabelMap[settingsStore.safetyLevel] }}</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
        </div>

        <!-- 系统分组 -->
        <p class="settings-group__label">系统</p>
        <div class="settings-card">
          <div class="settings-item" @click="currentPage = 'monitor'">
            <div class="settings-item__info">
              <span class="settings-item__title">系统监控</span>
              <span class="settings-item__subtitle">性能统计 · 错误日志</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-item" @click="openUpdatePage">
            <div class="settings-item__info">
              <span class="settings-item__title">版本与更新</span>
              <span class="settings-item__subtitle">检查更新 · 一键升级 · 版本回滚</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
          <div class="settings-item" @click="router.push('/download')">
            <div class="settings-item__info">
              <span class="settings-item__title">导出下载</span>
              <span class="settings-item__subtitle">源码合集 .md · 工程包 .zip · 直接存到手机</span>
            </div>
            <PomeloIcon class="settings-item__arrow" name="chevron-right" :size="18" />
          </div>
        </div>

        <p class="settings-version">PomeloZ v{{ updateInfo?.version || appVersion }}</p>
      </div>
    </template>

    <!-- 版本与更新 -->
    <template v-else-if="currentPage === 'update'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">版本与更新</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div v-if="updateLoading" class="update-note">正在读取版本信息…</div>
        <template v-else>
          <div class="settings-card update-version">
            <div class="update-version__row">
              <span>当前版本</span>
              <b>v{{ updateInfo?.version || '未知' }}</b>
            </div>
            <div class="update-version__row">
              <span>运行方式</span>
              <b>{{ updateInfo?.can_self_update ? '安装版（支持应用内升级/回滚）' : '开发模式（不支持应用内替换）' }}</b>
            </div>
          </div>
          <p v-if="updateInfo && !updateInfo.can_self_update" class="update-note update-note--warn">
            当前是开发模式：可以查看版本和配置升级源，但一键升级与回滚只在安装版中可用。
          </p>

          <p class="settings-group__label">升级源</p>
          <div class="settings-card update-source">
            <input
              v-model="updateManifestUrl"
              class="field-input"
              placeholder="manifest.json 的 HTTPS 地址，或本地/共享文件路径（HTTP 远程地址会被拒绝）"
              autocapitalize="off"
              spellcheck="false"
            />
            <p class="update-note">远程升级源必须使用 HTTPS，且升级清单须带有效的 RSA-SHA256 签名；签名校验不通过会直接拒绝升级。</p>
            <div class="update-actions">
              <button class="detail-btn" :disabled="updateSaving" @click="saveUpdateSource">
                {{ updateSaving ? '保存中…' : '保存升级源' }}
              </button>
              <button class="detail-btn" :disabled="updateChecking || !updateManifestUrl.trim()" @click="checkUpdate">
                {{ updateChecking ? '检查中…' : '检查更新' }}
              </button>
            </div>
          </div>

          <div v-if="updateCheck" class="settings-card update-result">
            <div class="update-result__title">{{ updateCheck.message }}</div>
            <template v-if="updateCheck.latest_version">
              <div class="update-result__line">最新版本：v{{ updateCheck.latest_version }}（当前 v{{ updateCheck.current_version }}）</div>
              <div v-if="updateCheck.notes" class="update-result__line update-result__notes">{{ updateCheck.notes }}</div>
              <div v-if="updateCheck.update_available && updateCheck.signed" class="update-result__line">
                ✓ 升级清单签名校验通过（RSA-SHA256）
              </div>
              <div v-else-if="updateCheck.update_available" class="update-result__line update-note--warn">
                升级清单未带有效签名，无法一键升级
              </div>
              <div v-if="updateCheck.update_available && updateCheck.sha256" class="update-result__line">
                安装包校验：sha256 {{ updateCheck.sha256.slice(0, 12) }}…（升级时自动校验）
              </div>
            </template>
          </div>

          <p class="settings-group__label">升级与回滚</p>
          <div class="settings-card update-actions-card">
            <div class="update-actions">
              <button class="detail-btn" :disabled="updateBusy || !updateInfo?.can_self_update" @click="backupNow">
                手动备份当前版本
              </button>
              <button
                class="detail-btn detail-btn--primary"
                :disabled="updateBusy || !updateInfo?.can_self_update || !updateCheck?.update_available"
                @click="applyUpdate"
              >
                {{ updateBusy ? '处理中…' : `一键升级${updateCheck?.latest_version ? '到 v' + updateCheck.latest_version : ''}` }}
              </button>
            </div>
            <p v-if="updateProgress" class="update-progress">{{ updateProgress }}</p>
          </div>

          <p class="settings-group__label">版本备份（保留最近 {{ updateBackups.length || 0 }} 个）</p>
          <div v-if="!updateBackups.length" class="update-note">还没有版本备份。升级前会自动备份当前版本，也可以先手动备份一次。</div>
          <div v-else class="settings-card">
            <div v-for="b in updateBackups" :key="b.id" class="update-backup">
              <div class="update-backup__info">
                <span class="update-backup__label">{{ b.label || b.id }}</span>
                <span class="update-backup__meta">{{ b.id }}</span>
              </div>
              <button
                class="detail-btn update-backup__btn"
                :disabled="updateBusy || !updateInfo?.can_self_update || !b.available"
                @click="rollbackToBackup(b)"
              >
                回滚到此版本
              </button>
            </div>
          </div>
        </template>
      </div>
    </template>

    <!-- 模型配置详情页 -->
    <template v-else-if="currentPage === 'model'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">模型配置</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div v-if="selfCheckOk === false && providerIssues.length" class="provider-check">
          <div
            v-for="(issue, i) in providerIssues"
            :key="i"
            class="provider-check__item"
            :class="`provider-check__item--${issue.level}`"
          >
            {{ issue.message }}
          </div>
        </div>
        <div v-else-if="selfCheckOk === true" class="provider-check provider-check--ok">
          ✓ 模型配置检查通过
        </div>
        <div class="detail-section">
          <span class="detail-label">运行模式</span>
          <div class="mode-selector">
            <button
              v-for="m in modes"
              :key="m.value"
              class="mode-btn"
              :class="{ active: settingsStore.mode === m.value }"
              @click="settingsStore.mode = m.value"
            >
              {{ m.label }}
            </button>
          </div>
          <p class="detail-hint">{{ modeHints[settingsStore.mode] }}</p>
        </div>

        <div v-for="provider in settingsStore.providers" :key="provider.name" class="provider-block">
          <div class="provider-block__header">
            <span class="provider-block__name">{{ provider.name.toUpperCase() }}</span>
            <button
              v-if="settingsStore.currentProvider === provider.name"
              class="current-badge"
            >
              当前使用
            </button>
            <button
              v-else-if="provider.enabled"
              class="use-btn"
              @click="switchProvider(provider.name)"
            >
              使用此模型
            </button>
            <label class="switch">
              <input v-model="provider.enabled" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
          <div v-if="provider.enabled" class="provider-block__fields">
            <div class="field-row">
              <label>Base URL</label>
              <input v-model="provider.baseUrl" class="field-input" />
            </div>
            <p v-if="provider.name === 'agnes'" class="detail-hint">
              国内站（platform.agnes-ai.cn 的 Key）：https://api.agnes-ai.cn/v1 ；国际站（agnes-ai.com 的 Key）：https://apihub.agnes-ai.com/v1 ，两边 Key 不通用。
            </p>
            <div class="field-row">
              <label>模型名</label>
              <input v-model="provider.model" class="field-input" />
            </div>
            <div class="key-pool">
              <div class="key-pool__header">
                <span class="key-pool__title">API Key 密钥池</span>
                <span class="key-pool__meta">{{ keyPoolSummary(provider) }}</span>
              </div>
              <p class="key-pool__hint">
                可以放多把 Key：调用时自动轮换分摊限流，某把失效或被限流会自动跳过换下一把，不用手动切换。
              </p>
              <div v-if="poolRows(provider).length" class="key-pool__list">
                <div
                  v-for="row in poolRows(provider)"
                  :key="row.uid"
                  class="key-pool__row"
                  :class="'is-' + row.state"
                >
                  <template v-if="editingKeySlot === row.uid">
                    <input
                      v-model="editingKeyValue"
                      class="field-input key-pool__edit-input"
                      type="text"
                      autocomplete="off"
                      spellcheck="false"
                      :placeholder="row.kind === 'new' ? '输入新的 Key' : '输入新的 Key 替换这一把（留空不改）'"
                      @keyup.enter="commitKeyEdit(provider, row)"
                    />
                    <div class="key-pool__row-actions">
                      <button class="key-chip key-chip--primary" @click="commitKeyEdit(provider, row)">确定</button>
                      <button class="key-chip" @click="editingKeySlot = ''">取消</button>
                    </div>
                  </template>
                  <template v-else>
                    <span class="key-pool__order">{{ row.order }}</span>
                    <code class="key-pool__masked">{{ row.masked }}</code>
                    <span class="key-badge" :class="'key-badge--' + row.state">{{ keyStateLabel(row) }}</span>
                    <div class="key-pool__row-actions">
                      <button class="key-chip" @click="startKeyEdit(row)">编辑</button>
                      <button class="key-chip key-chip--danger" @click="removeKeyRow(provider, row)">删除</button>
                    </div>
                  </template>
                </div>
              </div>
              <p v-else class="key-pool__empty">密钥池是空的，在下面粘贴 Key 添加。</p>
              <div class="key-pool__add">
                <textarea
                  v-model="newKeyDraft[provider.name]"
                  class="field-input key-pool__add-input"
                  rows="2"
                  autocomplete="off"
                  spellcheck="false"
                  placeholder="粘贴 API Key，可一次粘贴多把（每行一个）"
                ></textarea>
                <button class="key-pool__add-btn" @click="addKeysToPool(provider)">加入密钥池</button>
              </div>
              <p v-if="pendingKeyHint(provider)" class="key-pool__pending">{{ pendingKeyHint(provider) }}</p>
            </div>
          </div>
        </div>

        <button class="add-provider-btn" @click="addProvider">+ 添加模型（OpenAI兼容API）</button>

        <div class="settings-actions">
          <button class="detail-btn" :disabled="testing" @click="testConnection">
            {{ testing ? '测试中...' : '测试当前模型连接' }}
          </button>
          <span v-if="connectionResult" class="connection-result" :class="connectionResult.type">
            {{ connectionResult.message }}
          </span>
          <button class="save-btn" :class="{ saving: saving }" :disabled="saving" @click="saveAll">
            {{ saving ? '保存中...' : '保存配置' }}
          </button>
        </div>
      </div>
    </template>

    <!-- 记忆详情页 -->
    <template v-else-if="currentPage === 'memory'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">记忆</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <p class="settings-item__subtitle" style="padding:0 0 12px;">
          记忆按对话独立保存。AI会在对话中主动记住重要信息，你也可以手动添加。
        </p>

        <!-- 记忆列表 -->
        <div v-if="memories.length > 0" class="settings-card">
          <div v-for="(m, i) in memories" :key="m.id || i" class="settings-item" style="flex-direction:column;align-items:stretch;gap:8px;">
            <input v-if="editingIdx === i" v-model="editingText" class="mem-input" @keyup.enter="saveEdit(i)" />
            <template v-else>
              <div class="settings-item__info">
                <span class="settings-item__title">{{ m.content || m.text }}</span>
              </div>
            </template>
            <div style="display:flex;gap:8px;justify-content:flex-end;">
              <button v-if="editingIdx === i" class="action-btn" @click="saveEdit(i)">保存</button>
              <button v-if="editingIdx === i" class="action-btn" @click="editingIdx = -1">取消</button>
              <button v-else class="action-btn" @click="startEdit(i)">编辑</button>
              <button class="action-btn" @click="deleteMemory(i)">删除</button>
            </div>
          </div>
        </div>
        <p v-else class="settings-item__subtitle" style="padding: 16px;">还没有记忆</p>
        <div class="settings-card" style="margin-top:12px;">
          <input v-model="newMemoryText" class="mem-input" placeholder="添加新记忆..." @keyup.enter="addMemory" />
          <button class="save-btn" style="margin-top:8px;" @click="addMemory">添加记忆</button>
        </div>

        <div class="settings-actions">
          <button class="detail-btn detail-btn--danger" @click="clearMemory">清除所有记忆</button>
          <button class="save-btn" @click="saveAll">保存配置</button>
        </div>
      </div>
    </template>

    <!-- 后端连接详情页 -->
    <template v-else-if="currentPage === 'backend'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">后端连接</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div class="detail-section">
          <div class="field-row">
            <label>后端地址</label>
            <input v-model="settingsStore.backendUrl" class="field-input" placeholder="" />
            <p class="field-hint">手机端必须填电脑的局域网 IP（如 http://192.168.1.5:8765），填 localhost 会指向手机自己导致连接失败</p>
          </div>

          <div class="detail-actions">
            <button class="detail-btn" @click="testConnection">
              {{ testing ? '测试中...' : '测试连接' }}
            </button>
            <span v-if="connectionResult" class="connection-result" :class="connectionResult.type">
              {{ connectionResult.message }}
            </span>
          </div>
        </div>

        <div class="settings-actions">
          <button class="save-btn" @click="saveAll">保存配置</button>
        </div>
      </div>
    </template>

    <!-- 项目管理详情页 -->
    <template v-else-if="currentPage === 'projects'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">项目管理</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div v-for="project in projectStore.projects" :key="project.id" class="project-row">
          <div class="project-row__info" @click="switchProject(project.id)">
            <span class="project-row__name" :class="{ active: project.id === projectStore.currentProjectId }">
              {{ project.name }}
            </span>
            <span class="project-row__path">{{ project.path }}</span>
          </div>
          <button class="project-row__delete" @click="removeProject(project.id)">
            <PomeloIcon name="trash" :size="16" />
          </button>
        </div>

        <div class="add-project">
          <input v-model="newProjectName" class="field-input" placeholder="项目名称" />
          <div class="path-input-row">
            <input v-model="newProjectPath" class="field-input" placeholder="项目路径 (如 C:/my-project)" />
            <button class="detail-btn browse-btn" @click="openBrowser">浏览</button>
          </div>
          <button class="detail-btn" @click="addNewProject">添加项目</button>
        </div>

        <!-- 目录浏览器弹窗 -->
        <div v-if="browserOpen" class="browser-overlay" @click.self="browserOpen = false">
          <div class="browser-modal">
            <div class="browser-modal__header">
              <span>选择目录</span>
              <button @click="browserOpen = false">✕</button>
            </div>
            <div class="browser-modal__path">{{ browserCurrent || '~' }}</div>
            <div class="browser-modal__list">
              <div v-if="browserParent" class="browser-item" @click="browseTo(browserParent)">📁 ..</div>
              <div v-for="d in browserDirs" :key="d.path" class="browser-item" @click="browseTo(d.path)">
                📁 {{ d.name }}
              </div>
              <div v-if="!browserDirs.length" class="browser-empty">没有子目录</div>
            </div>
            <div class="browser-modal__footer">
              <button class="detail-btn" @click="confirmBrowser">选择此目录</button>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- 内置工具详情页 -->
    <template v-else-if="currentPage === 'tools'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">内置工具</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div class="settings-card">
          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">文件操作工具</span>
              <span class="settings-item__subtitle">Read / Write / Edit / Glob / Grep</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.enableFileTools" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
          <div class="settings-divider"></div>
          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">Shell 执行工具</span>
              <span class="settings-item__subtitle">PowerShell 安全执行</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.enableShellTools" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
          <div class="settings-divider"></div>
          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">Git 工具</span>
              <span class="settings-item__subtitle">版本控制操作</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.enableGitTools" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
          <div class="settings-divider"></div>
          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">截图转文字（本地 OCR）</span>
              <span class="settings-item__subtitle">模型看不了图时，先用本机 OCR 读出截图里的文字</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.ocrFallback" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
        </div>

        <div class="settings-actions">
          <button class="save-btn" @click="saveAll">保存配置</button>
        </div>
      </div>
    </template>

    <!-- 安全设置详情页 -->
    <template v-else-if="currentPage === 'safety'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">安全设置</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div class="detail-section">
          <span class="detail-label">安全等级</span>
          <div class="mode-selector">
            <button
              v-for="l in safetyLevels"
              :key="l.value"
              class="mode-btn"
              :class="{ active: settingsStore.safetyLevel === l.value }"
              :disabled="settingsStore.safetyApplying"
              @click="selectSafetyLevel(l.value)"
            >
              {{ l.label }}
            </button>
          </div>
          <p class="safety-desc">{{ safetyDescMap[settingsStore.safetyLevel] }}</p>
        </div>

        <div class="settings-card">
          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">自动批准只读操作</span>
              <span class="settings-item__subtitle">读取文件等只读操作无需确认</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.autoApproveReadOnly" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>

          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">自动批准文件操作</span>
              <span class="settings-item__subtitle">写入/编辑文件无需确认（有风险）</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.autoApproveFileOps" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>

          <div class="field-row field-row--switch">
            <div>
              <span class="settings-item__title">自动批准 Shell 命令</span>
              <span class="settings-item__subtitle">执行命令无需确认（高风险！）</span>
            </div>
            <label class="switch">
              <input v-model="settingsStore.autoApproveShell" type="checkbox" />
              <span class="slider"></span>
            </label>
          </div>
        </div>

        <div class="settings-card">
          <div class="field-row">
            <div>
              <span class="settings-item__title">确认窗口（分钟）</span>
              <span class="settings-item__subtitle">确认一次后，N分钟内自动批准后续操作。0=每次都确认</span>
            </div>
            <input
              v-model.number="settingsStore.confirmationWindowMinutes"
              type="number"
              class="number-input"
              min="0"
              max="60"
            />
          </div>
        </div>

        <div class="detail-section">
          <span class="detail-label">项目目录白名单</span>
          <p class="detail-hint">只有位于这些根目录下的文件夹才能被添加为项目（后端强制校验）。内置默认目录不可移除；自定义目录可添加 SMB/共享盘、其他分区的项目区等。</p>
          <div class="settings-card">
            <div v-if="!projectRoots.length" class="project-row__path">正在读取白名单…</div>
            <div v-for="root in projectRoots" :key="root" class="project-row">
              <div class="project-row__info">
                <span class="project-row__path">{{ root }}</span>
                <span class="settings-item__subtitle">{{ isDefaultProjectRoot(root) ? '内置默认目录（不可移除）' : '自定义白名单目录' }}</span>
              </div>
              <button
                class="project-row__delete"
                :disabled="projectRootBusy || isDefaultProjectRoot(root)"
                @click="removeProjectRoot(root)"
              >
                移除
              </button>
            </div>
            <div class="update-actions">
              <input
                v-model="newProjectRoot"
                class="field-input"
                placeholder="输入绝对路径，例如 D:\code"
                autocapitalize="off"
                spellcheck="false"
                @keyup.enter="addProjectRoot"
              />
              <button
                class="detail-btn"
                :disabled="projectRootBusy || !newProjectRoot.trim()"
                @click="addProjectRoot"
              >
                {{ projectRootBusy ? '处理中…' : '添加目录' }}
              </button>
            </div>
          </div>
        </div>

        <div class="settings-actions">
          <button class="save-btn" @click="saveAll">保存配置</button>
        </div>
      </div>
    </template>

    <!-- 系统监控详情页 -->
    <template v-else-if="currentPage === 'monitor'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">系统监控</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <div class="settings-card">
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">Agent 后端</span>
              <span class="settings-item__subtitle">{{ agentStatus.agent_backend }}</span>
            </div>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">Relay 状态</span>
              <span class="settings-item__subtitle">{{ agentStatus.relay_enabled ? '已连接' : '未连接' }}</span>
            </div>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">Agent ID</span>
              <span class="settings-item__subtitle">{{ agentStatus.agent_id }}</span>
            </div>
          </div>
        </div>

        <!-- 错误日志 -->
        <p class="settings-group__label">错误日志</p>
        <div v-if="monitorErrors.length > 0" class="settings-card">
          <div v-for="(e, i) in monitorErrors" :key="i" class="error-log-item">
            <span class="error-log-type">{{ e.error_type }}</span>
            <span class="error-log-msg">{{ e.message }}</span>
            <span class="error-log-time">{{ formatTime(e.timestamp) }}</span>
          </div>
        </div>
        <p v-else class="settings-item__subtitle" style="padding: 16px;">暂无错误</p>

        <!-- 性能统计 -->
        <p class="settings-group__label">性能统计</p>
        <div v-if="monitorStats" class="settings-card">
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">总请求数</span>
              <span class="settings-item__subtitle">{{ monitorStats.total_requests || 0 }}</span>
            </div>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">平均响应时间</span>
              <span class="settings-item__subtitle">{{ monitorStats.avg_duration_ms || 0 }}ms</span>
            </div>
          </div>
          <div class="settings-divider"></div>
          <div class="settings-item">
            <div class="settings-item__info">
              <span class="settings-item__title">错误率</span>
              <span class="settings-item__subtitle">{{ monitorStats.error_rate || 0 }}%</span>
            </div>
          </div>
        </div>

        <div class="settings-actions">
          <button class="detail-btn detail-btn--danger" @click="clearMonitorLogs">清空监控日志</button>
        </div>
      </div>
    </template>

    <!-- 系统提示词详情页 -->
    <template v-else-if="currentPage === 'prompt'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">系统提示词</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <p class="detail-hint" style="margin-bottom:12px;">
          在这里写你的自定义指令，AI 会在每次对话时自动遵循。比如"用简洁的中文回答""写代码时加注释"等。
        </p>
        <textarea
          v-model="customPrompt"
          class="prompt-textarea"
          placeholder="例如：&#10;- 回答用简洁的中文，不要废话&#10;- 写代码时加中文注释&#10;- 完成后主动总结改了什么"
          rows="10"
        ></textarea>
        <div class="settings-actions">
          <button class="save-btn" @click="savePrompt">保存提示词</button>
        </div>
      </div>
    </template>

    <!-- 自定义工具详情页 -->
    <template v-else-if="currentPage === 'custom_tools'">
      <header class="settings-header">
        <button class="settings-header__back" @click="currentPage = 'main'">
          <PomeloIcon name="chevron-left" :size="20" />
        </button>
        <h1 class="settings-header__title">自定义工具</h1>
        <div style="width: 40px"></div>
      </header>

      <div class="settings-content">
        <p class="detail-hint" style="margin-bottom:12px;">
          写 Python 函数，AI 就能调用。函数名就是工具名，参数是 args 字符串。
          <strong>注意：自定义工具会执行任意 Python 代码。在「始终询问 / 按需确认」档每次调用前都会要求你确认；切到「全部允许」后会直接执行，请只保存你信任的代码。</strong>
        </p>

        <div v-for="(tool, i) in customTools" :key="i" class="custom-tool-block">
          <div class="custom-tool__header">
            <input v-model="tool.name" class="field-input tool-name-input" placeholder="工具名（如 get_weather）" />
            <label class="switch">
              <input v-model="tool.enabled" type="checkbox" />
              <span class="slider"></span>
            </label>
            <button class="project-row__delete" @click="customTools.splice(i, 1)">
              <PomeloIcon name="trash" :size="16" />
            </button>
          </div>
          <input v-model="tool.description" class="field-input" placeholder="工具描述（AI什么时候用这个工具）" />
          <textarea
            v-model="tool.code" class="prompt-textarea code-textarea" rows="6"
            placeholder="async def my_tool(args):&#10;    # args 是字符串&#10;    return '结果'"
          ></textarea>
        </div>

        <button class="add-provider-btn" @click="addCustomTool">+ 添加自定义工具</button>

        <div class="settings-actions">
          <button class="save-btn" @click="saveCustomTools">保存工具</button>
        </div>
      </div>
    </template>

    <!-- 保存成功/失败提示 -->
    <Transition name="toast">
      <div v-if="saveToast.show" class="save-toast" :class="saveToast.type">
        <PomeloIcon v-if="saveToast.type === 'success'" name="check" :size="18" />
        <PomeloIcon v-else name="alert" :size="18" />
        {{ saveToast.message }}
      </div>
    </Transition>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, watch } from 'vue'
import type { MemoryItem, BrowserDirItem, UpdateInfo, UpdateCheckInfo, VersionBackup, ProviderIssue, MonitorErrorItem, MonitorStats, CustomToolItem } from '@/types/api'
import { errorMessage } from '@/utils/error'
import PomeloIcon from '@/components/PomeloIcon.vue'
import { useRouter } from 'vue-router'
import { useSettingsStore, type ProviderConfig } from '@/stores/settings'
import { useProjectStore } from '@/stores/project'
import { useChatStore } from '@/stores/chat'
import { toast, inputDialog, confirmDialog } from '@/utils/dialog'
import { ACCENTS, accentLabel as accentLabelOf } from '@/utils/accent'

const router = useRouter()
const settingsStore = useSettingsStore()
const projectStore = useProjectStore()
const chatStore = useChatStore()
const accentLabel = computed(() => accentLabelOf(settingsStore.accent))

const agentStatus = ref({ agent_backend: 'builtin', relay_enabled: false, agent_id: '' })
const memories = ref<MemoryItem[]>([])
const editingIdx = ref(-1)
const editingText = ref('')
const newMemoryText = ref('')

function startEdit(i: number) {
  editingIdx.value = i
  editingText.value = memories.value[i].content || memories.value[i].text || ''
}
function saveEdit(i: number) {
  if (memories.value[i]) {
    memories.value[i].content = editingText.value
    const id = memories.value[i].id
    if (id) {
      settingsStore.apiFetch(`/memory/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: editingText.value }),
      }).catch(() => {})
    }
  }
  editingIdx.value = -1
}
async function addMemory() {
  if (!newMemoryText.value.trim()) return
  await settingsStore.apiFetch('/memory', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content: newMemoryText.value, memory_type: 'long_term' }),
  })
  newMemoryText.value = ''
  loadMemories()
}
async function loadMemories() {
  try {
    const r = await settingsStore.apiFetch('/memory?limit=200')
    if (r.ok) {
      const d = await r.json()
      memories.value = d.memories || []
    }
  } catch {}
}
async function deleteMemory(i: number) {
  const id = memories.value[i]?.id
  if (id) {
    await settingsStore.apiFetch(`/memory/${id}`, { method: 'DELETE' })
  }
  memories.value.splice(i, 1)
}
onMounted(async () => {
  projectStore.loadProjects()
  try {
    const r = await settingsStore.apiFetch('/status')
    if (r.ok) agentStatus.value = await r.json()
  } catch {}
  // 以后端 providers.yaml 为准同步模型元数据（不回传密钥）
  await settingsStore.syncProvidersFromBackend()
  await loadProviderSelfCheck()
})

async function switchProvider(name: string) {
  try {
    const r = await settingsStore.apiFetch('/api/providers/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    })
    if (r.ok) {
      settingsStore.currentProvider = name
    }
  } catch {
    toast('切换失败', 'error')
  }
}

// 当前页面
// 目录浏览器
const browserOpen = ref(false)
const browserCurrent = ref('')
const browserDirs = ref<BrowserDirItem[]>([])
const browserParent = ref('')

async function openBrowser() {
  browserOpen.value = true
  await browseDir(browserCurrent.value || newProjectPath.value || '')
}
async function browseDir(path: string) {
  try {
    const r = await settingsStore.apiFetch(`/browse?path=${encodeURIComponent(path)}`)
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    const data = await r.json()
    browserCurrent.value = data.current || path
    browserDirs.value = data.dirs || []
    browserParent.value = data.parent || ''
  } catch (e) {
    console.error(e)
  }
}
function browseTo(path: string) {
  return browseDir(path)
}
function confirmBrowser() {
  newProjectPath.value = browserCurrent.value
  browserOpen.value = false
}

const currentPage = ref<'main' | 'model' | 'memory' | 'backend' | 'projects' | 'tools' | 'safety' | 'monitor' | 'prompt' | 'custom_tools' | 'update'>('main')

// ── 版本与更新 ──
const appVersion = __APP_VERSION__
const updateInfo = ref<UpdateInfo | null>(null)
const updateLoading = ref(false)
const updateManifestUrl = ref('')
const updateSaving = ref(false)
const updateChecking = ref(false)
const updateCheck = ref<UpdateCheckInfo | null>(null)
const updateBusy = ref(false)
const updateProgress = ref('')
const updateBackups = ref<VersionBackup[]>([])

function openUpdatePage() {
  currentPage.value = 'update'
  loadUpdateInfo()
}

// ── 安全设置：项目目录白名单 ──
const projectRoots = ref<string[]>([])
const projectRootDefaults = ref<string[]>([])
const newProjectRoot = ref('')
const projectRootBusy = ref(false)

function _normRootPath(p: string) {
  return String(p || '').trim().replace(/[\\/]+$/, '').toLowerCase()
}

function isDefaultProjectRoot(root: string) {
  const k = _normRootPath(root)
  return projectRootDefaults.value.some(d => _normRootPath(d) === k)
}

function openSafetyPage() {
  currentPage.value = 'safety'
}

async function loadProjectRoots() {
  try {
    const r = await settingsStore.apiFetch('/safety/project-roots')
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '读取项目白名单失败')
    projectRoots.value = Array.isArray(d.roots) ? d.roots : []
    projectRootDefaults.value = Array.isArray(d.defaults) ? d.defaults : []
  } catch (e) {
    showToast('error', errorMessage(e) || '读取项目白名单失败，请确认后端已连接')
  }
}

async function addProjectRoot() {
  const path = newProjectRoot.value.trim()
  if (!path || projectRootBusy.value) return
  projectRootBusy.value = true
  try {
    const r = await settingsStore.apiFetch(`/safety/project-roots?path=${encodeURIComponent(path)}`, { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '添加失败')
    projectRoots.value = Array.isArray(d.roots) ? d.roots : projectRoots.value
    newProjectRoot.value = ''
    showToast('success', '已加入项目目录白名单')
  } catch (e) {
    showToast('error', errorMessage(e) || '添加失败')
  } finally {
    projectRootBusy.value = false
  }
}

async function removeProjectRoot(root: string) {
  if (projectRootBusy.value || isDefaultProjectRoot(root)) return
  const ok = await confirmDialog(`从白名单移除后，位于该目录下的项目将无法再被添加或访问：\n\n${root}\n\n确定移除？`, '移除项目根目录白名单')
  if (!ok) return
  projectRootBusy.value = true
  try {
    const r = await settingsStore.apiFetch(`/safety/project-roots?path=${encodeURIComponent(root)}`, { method: 'DELETE' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '移除失败')
    projectRoots.value = Array.isArray(d.roots) ? d.roots : projectRoots.value
    showToast('success', '已从白名单移除')
  } catch (e) {
    showToast('error', errorMessage(e) || '移除失败')
  } finally {
    projectRootBusy.value = false
  }
}

async function loadUpdateInfo() {
  updateLoading.value = true
  try {
    const r = await settingsStore.apiFetch('/system/version')
    const d = await r.json().catch(() => ({}))
    if (r.ok) {
      updateInfo.value = d
      updateBackups.value = d.backups || []
      updateManifestUrl.value = d.update_manifest_url || ''
    } else {
      showToast('error', d?.detail || '读取版本信息失败')
    }
  } catch (e) {
    showToast('error', errorMessage(e) || '读取版本信息失败，请确认后端已连接')
  } finally {
    updateLoading.value = false
  }
}

async function saveUpdateSource() {
  if (updateSaving.value) return
  updateSaving.value = true
  try {
    const r = await settingsStore.apiFetch('/system/update/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ manifest_url: updateManifestUrl.value.trim() }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '保存失败')
    updateManifestUrl.value = d.update_manifest_url || ''
    updateCheck.value = null
    showToast('success', updateManifestUrl.value ? '升级源已保存' : '已清空升级源')
  } catch (e) {
    showToast('error', errorMessage(e) || '保存升级源失败')
  } finally {
    updateSaving.value = false
  }
}

async function checkUpdate() {
  if (updateChecking.value) return
  updateChecking.value = true
  updateCheck.value = null
  try {
    const r = await settingsStore.apiFetch('/system/update/check')
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '检查更新失败')
    updateCheck.value = d
    if (d.update_available) showToast('success', `发现新版本 v${d.latest_version}`)
    else if (!d.configured || String(d.message || '').startsWith('检查更新失败')) showToast('error', d.message || '检查更新失败')
  } catch (e) {
    showToast('error', errorMessage(e) || '检查更新失败')
  } finally {
    updateChecking.value = false
  }
}

function wait(ms: number) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

async function waitForServiceRestart(predicate: (info: UpdateInfo) => boolean, timeoutMs = 120000): Promise<UpdateInfo | null> {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    await wait(2000)
    try {
      const r = await settingsStore.apiFetch('/system/version')
      if (r.ok) {
        const info = await r.json()
        if (predicate(info)) return info
      }
    } catch {
      /* 服务重启中，稍后继续探测 */
    }
  }
  return null
}

async function backupNow() {
  if (updateBusy.value) return
  updateBusy.value = true
  updateProgress.value = '正在备份当前版本…'
  try {
    const r = await settingsStore.apiFetch('/system/update/backup', { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '备份失败')
    updateBackups.value = d.backups || []
    updateProgress.value = ''
    showToast('success', `已备份当前版本（${d.backup?.id || ''}）`)
  } catch (e) {
    updateProgress.value = ''
    showToast('error', errorMessage(e) || '备份失败')
  } finally {
    updateBusy.value = false
  }
}

async function applyUpdate() {
  if (updateBusy.value) return
  const target = updateCheck.value?.latest_version
  if (!updateInfo.value?.can_self_update) {
    showToast('error', '开发模式不支持应用内升级')
    return
  }
  if (!updateCheck.value?.update_available) {
    showToast('error', '请先检查更新并确认有新版本')
    return
  }
  const ok = await confirmDialog(
    `将下载并升级到 v${target}。\n\n升级前会自动备份当前 v${updateInfo.value?.version}，升级期间服务会短暂重启（约几秒）；如果升级失败会自动恢复备份并重启。`,
    '一键升级？'
  )
  if (!ok) return
  updateBusy.value = true
  updateProgress.value = '正在下载、校验并准备升级脚本，随后服务会自动重启…'
  try {
    const r = await settingsStore.apiFetch('/system/update/apply', { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '启动升级失败')
    updateProgress.value = `正在升级到 v${d.target_version || target}，等旧服务退出后自动替换并重启…`
    const info = await waitForServiceRestart(() => true)
    if (!info) {
      updateProgress.value = ''
      showToast('error', '等待服务重启超时，请稍后重新打开应用并回到这里查看版本')
    } else {
      updateInfo.value = info
      updateBackups.value = info.backups || updateBackups.value
      updateProgress.value = ''
      updateCheck.value = null
      if (target && info.version !== target) {
        showToast('error', `服务已重启，但当前版本是 v${info.version}，与目标 v${target} 不一致，请检查升级包`)
      } else {
        showToast('success', `已升级到 v${info.version}，建议刷新页面或重新打开应用`)
      }
    }
  } catch (e) {
    updateProgress.value = ''
    showToast('error', errorMessage(e) || '升级失败')
  } finally {
    updateBusy.value = false
  }
}

async function rollbackToBackup(b: VersionBackup) {
  if (updateBusy.value) return
  if (!updateInfo.value?.can_self_update) {
    showToast('error', '开发模式不支持应用内回滚')
    return
  }
  const ok = await confirmDialog(
    `回滚会用备份 ${b.label || b.id}（v${b.version || '未知'}）覆盖当前程序和前端页面，然后服务自动重启。\n\n当前对话和项目文件不受影响。`,
    '回滚到这个备份？'
  )
  if (!ok) return
  updateBusy.value = true
  updateProgress.value = `正在准备回滚到 ${b.label || b.id}…`
  try {
    const r = await settingsStore.apiFetch('/system/update/rollback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ backup_id: b.id }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '启动回滚失败')
    updateProgress.value = '服务正在重启并切换到备份版本…'
    const info = await waitForServiceRestart(() => true)
    if (!info) {
      updateProgress.value = ''
      showToast('error', '等待服务重启超时，请稍后重新打开应用并回到这里查看版本')
    } else {
      updateInfo.value = info
      updateBackups.value = info.backups || []
      updateProgress.value = ''
      showToast('success', `已回滚，当前版本 v${info.version}，建议刷新页面或重新打开应用`)
    }
  } catch (e) {
    updateProgress.value = ''
    showToast('error', errorMessage(e) || '回滚失败')
  } finally {
    updateBusy.value = false
  }
}

// 保存状态
const saving = ref(false)
const saveToast = reactive({
  show: false,
  type: 'success' as 'success' | 'error',
  message: '',
})

function showToast(type: 'success' | 'error', message: string) {
  saveToast.type = type
  saveToast.message = message
  saveToast.show = true
  setTimeout(() => {
    saveToast.show = false
  }, 2500)
}

// 模型配置自检 + 连接测试结果
const providerIssues = ref<ProviderIssue[]>([])
const selfCheckOk = ref<boolean | null>(null)

async function loadProviderSelfCheck() {
  try {
    const r = await settingsStore.apiFetch('/providers/self-check')
    if (!r.ok) return
    const data = await r.json()
    providerIssues.value = data.issues || []
    selfCheckOk.value = !!data.ok
  } catch { /* 后端离线时不阻塞设置页 */ }
}

// 测试连接
const testing = ref(false)
const connectionResult = ref<{ type: 'success' | 'error'; message: string } | null>(null)

// ------------------------------------------------------------------ 密钥池（多 Key 轮换）
interface PoolRow {
  uid: string
  kind: 'saved' | 'new'
  index?: number
  newIndex?: number
  masked: string
  state: string
  cooldownSeconds?: number
  draftValue?: string
  order: number
}
const editingKeySlot = ref('')
const editingKeyValue = ref('')
const newKeyDraft = reactive<Record<string, string>>({})

/** 本地脱敏（和后台同一规则），待保存的新 Key 也不在界面上显示明文 */
function localMaskKey(k: string): string {
  const s = (k || '').trim()
  if (!s) return ''
  if (s.length <= 8) return '…' + s.slice(-2)
  if (s.length <= 16) return '…' + s.slice(-4)
  return s.slice(0, 4) + '…' + s.slice(-4)
}

/** 把「后端已保存的池 + 本次编辑暂存」合成界面上的行列表 */
function poolRows(p: ProviderConfig): PoolRow[] {
  const saved = Array.isArray(p.keys) ? p.keys : []
  const removed = new Set(p.removedKeys || [])
  const rows: PoolRow[] = []
  saved.forEach((k, i) => {
    if (removed.has(i)) return
    const edit = (p.keyEdits?.[i] || '').trim()
    rows.push({
      uid: `saved-${i}`,
      kind: 'saved',
      index: i,
      masked: edit ? localMaskKey(edit) : (k.masked || '已保存密钥'),
      state: edit ? 'pending' : (k.state || 'ok'),
      cooldownSeconds: edit ? 0 : (k.cooldown_seconds || 0),
      draftValue: edit || undefined,
      order: rows.length + 1,
    })
  })
  ;(p.newKeys || []).forEach((k, n) => {
    rows.push({
      uid: `new-${n}`,
      kind: 'new',
      newIndex: n,
      masked: localMaskKey(k),
      state: 'pending',
      draftValue: k,
      order: rows.length + 1,
    })
  })
  return rows
}

function keyStateLabel(row: PoolRow): string {
  switch (row.state) {
    case 'cooling': {
      const s = Math.max(0, Math.round(row.cooldownSeconds || 0))
      if (s >= 3600) return `冷却中 ${Math.ceil(s / 3600)}h`
      if (s >= 60) return `冷却中 ${Math.ceil(s / 60)}min`
      return s > 0 ? `冷却中 ${s}s` : '冷却中'
    }
    case 'auth_failed': return '已失效'
    case 'error': return '异常'
    case 'pending': return '待保存'
    default: return '正常'
  }
}

function keyPoolSummary(p: ProviderConfig): string {
  const rows = poolRows(p)
  if (!rows.length) return '未配置'
  const pending = rows.filter(r => r.state === 'pending').length
  const bad = rows.filter(r => r.state === 'auth_failed' || r.state === 'error').length
  const cooling = rows.filter(r => r.state === 'cooling').length
  const ok = rows.length - pending - bad - cooling
  const parts = [`共 ${rows.length} 把`]
  if (ok) parts.push(`${ok} 正常`)
  if (cooling) parts.push(`${cooling} 冷却中`)
  if (bad) parts.push(`${bad} 失效`)
  if (pending) parts.push(`${pending} 待保存`)
  return parts.join(' · ')
}

function pendingKeyHint(p: ProviderConfig): string {
  const dirty = !!(p.keyEdits && Object.keys(p.keyEdits).length)
    || !!(p.newKeys && p.newKeys.length)
    || !!(p.removedKeys && p.removedKeys.length)
  return dirty ? '密钥池有改动还没保存，点下方「保存配置」后生效。' : ''
}

function startKeyEdit(row: PoolRow) {
  editingKeySlot.value = row.uid
  editingKeyValue.value = row.draftValue || ''
}

function commitKeyEdit(p: ProviderConfig, row: PoolRow) {
  const val = editingKeyValue.value.trim()
  if (/\s/.test(val)) {
    showToast('error', '一次只能填一个 Key，不能包含空格或换行')
    return
  }
  if (row.kind === 'saved' && row.index != null) {
    const edits = { ...(p.keyEdits || {}) }
    if (val) edits[row.index] = val
    else delete edits[row.index] // 留空 = 放弃这次替换，保留原来那把
    p.keyEdits = Object.keys(edits).length ? edits : undefined
  } else if (row.kind === 'new' && row.newIndex != null) {
    const added = [...(p.newKeys || [])]
    if (val) added[row.newIndex] = val
    else added.splice(row.newIndex, 1)
    p.newKeys = added.length ? added : undefined
  }
  editingKeySlot.value = ''
  editingKeyValue.value = ''
}

function removeKeyRow(p: ProviderConfig, row: PoolRow) {
  if (row.kind === 'saved' && row.index != null) {
    const edits = { ...(p.keyEdits || {}) }
    delete edits[row.index]
    p.keyEdits = Object.keys(edits).length ? edits : undefined
    p.removedKeys = Array.from(new Set([...(p.removedKeys || []), row.index]))
  } else if (row.kind === 'new' && row.newIndex != null) {
    const added = [...(p.newKeys || [])]
    added.splice(row.newIndex, 1)
    p.newKeys = added.length ? added : undefined
  }
  // 删除后下标会前移，直接退出编辑态，避免编辑框挂到别的行上
  if (editingKeySlot.value) {
    editingKeySlot.value = ''
    editingKeyValue.value = ''
  }
}

function addKeysToPool(p: ProviderConfig) {
  const raw = (newKeyDraft[p.name] || '').trim()
  if (!raw) {
    showToast('error', '请先粘贴 API Key')
    return
  }
  const parts = raw.split(/[\s,;]+/).map(s => s.trim()).filter(Boolean)
  const existing = new Set([...(p.newKeys || []), ...Object.values(p.keyEdits || {})].map(s => s.trim()))
  const add: string[] = []
  for (const k of parts) {
    if (!existing.has(k)) {
      add.push(k)
      existing.add(k)
    }
  }
  if (!add.length) {
    showToast('error', '这些 Key 已经在待保存列表里了')
    return
  }
  p.newKeys = [...(p.newKeys || []), ...add]
  newKeyDraft[p.name] = ''
  showToast('success', `已加入密钥池 ${add.length} 把，点「保存配置」生效`)
}

function failStateLabel(state: string): string {
  if (state === 'auth_failed') return 'Key 已失效'
  if (state === 'cooling') return '被限流'
  return '连接异常'
}
const connectUrl = ref('')
const showConnectQR = ref(false)

// 展开「连接手机」时取一次配对码，点开就能看到
watch(showConnectQR, (v) => {
  if (v) void fetchPairCode()
})
// Tauri 环境下 img src 需要完整地址（不走 fetch 拦截）
const qrBase = '__TAURI_INTERNALS__' in window ? 'http://127.0.0.1:8765' : ''

// 二维码现在是受保护接口，<img> 带不了 header，只能把 token 拼在 query 上
const qrSrc = computed(() => {
  const t = settingsStore.apiToken
  return `${qrBase}/api/connect-qr?_=${Date.now()}${t ? `&token=${encodeURIComponent(t)}` : ''}`
})

// 配对码：电脑页面显示，手机上直接输，比切换设备扫码快
const pairCode = ref('')
const pairCodeTtl = ref(0)

async function fetchPairCode() {
  try {
    const r = await settingsStore.apiFetch('/auth/pair-code')
    if (!r.ok) return
    const data = await r.json()
    pairCode.value = data?.code || ''
    pairCodeTtl.value = data?.expires_in || 0
  } catch {
    pairCode.value = ''
  }
}

// 获取连接信息
async function fetchConnectInfo() {
  try {
    const r = await settingsStore.apiFetch('/connect-info')
    const d = await r.json()
    connectUrl.value = d.url || ''
  } catch { connectUrl.value = '' }
}
fetchConnectInfo()

async function testConnection() {
  testing.value = true
  connectionResult.value = null
  try {
    // 现在真的拿当前模型发一条最小请求；允许测试设置页尚未保存的 Key/地址/模型。
    const providerName = settingsStore.currentProvider || settingsStore.providers.find(p => p.enabled)?.name
    const cfg = settingsStore.providers.find(p => p.name === providerName)
    if (!providerName || !cfg) {
      connectionResult.value = { type: 'error', message: '还没有配置可用模型' }
      return
    }
    const res = await settingsStore.apiFetch('/test-connection', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        provider: providerName,
        // 不传单个 Key 时，后端会把已保存密钥池里的每一把都测一遍并返回结果
        api_key: cfg.apiKey || undefined,
        base_url: cfg.baseUrl || undefined,
        model: cfg.model || undefined,
      }),
    })
    const data = await res.json().catch(() => ({}))
    const keyResults: Array<{ index: number; masked: string; ok: boolean; state: string; error?: string }> =
      Array.isArray(data.keys) ? data.keys : []
    // 把每把 Key 的测试结果同步回密钥池框的状态
    if (res.ok && cfg.keys && keyResults.length) {
      cfg.keys = cfg.keys.map((k, i) => {
        const r = keyResults.find(x => x.index === i)
        if (!r) return k
        return { ...k, masked: r.masked || k.masked, state: r.ok ? 'ok' : (r.state || 'error'), cooldown_seconds: 0 }
      })
    }
    if (res.ok && data.status) {
      if (data.status === 'ok') {
        const n = Number(data.key_count || keyResults.length || 1)
        const suffix = n > 1 ? `（密钥池 ${n} 把 Key 全部正常）` : ''
        connectionResult.value = { type: 'success', message: `模型可用${suffix} - ${data.response || 'OK'}` }
      } else if (data.status === 'partial') {
        connectionResult.value = {
          type: 'error',
          message: `部分可用 - ${data.ok_count}/${data.key_count} 把 Key 正常，失效的已在密钥池标出`,
        }
      } else {
        const failed = keyResults.find(r => !r.ok)
        const why = failed
          ? `（${failed.masked || 'Key'}：${failStateLabel(failed.state)}${failed.error ? '，' + failed.error.slice(0, 80) : ''}）`
          : ''
        connectionResult.value = { type: 'error', message: `连接失败 - ${data.key_count || 1} 把 Key 均不可用${why}` }
      }
    } else if (!res.ok) {
      const detail = typeof data.detail === 'string' ? data.detail : ('HTTP ' + res.status)
      connectionResult.value = { type: 'error', message: `连接失败 - ${detail}` }
    } else {
      connectionResult.value = { type: 'error', message: '连接失败 - 后端返回异常' }
    }
    if (connectionResult.value) {
      let note = ''
      if (data.truncated) note += `（共 ${data.total_key_count} 把，只测了前 ${data.key_count} 把）`
      if (pendingKeyHint(cfg)) note += '（本次测的是已保存的密钥池，待保存改动请先点「保存配置」）'
      if (note) {
        connectionResult.value = { ...connectionResult.value, message: connectionResult.value.message + note }
      }
    }
  } catch {
    connectionResult.value = { type: 'error', message: '无法连接到后端，请确认后端已启动' }
  } finally {
    testing.value = false
  }
}

// 添加新模型
async function addProvider() {
  const name = await inputDialog('模型名称（如 deepseek/openai）')
  if (!name) return
  const clean = name.toLowerCase().replace(/[^a-z0-9]/g, '')
  if (!clean) return
  if (settingsStore.providers.some((p) => p.name === clean)) {
    showToast('error', '已存在同名模型')
    return
  }
  settingsStore.providers.push({
    name: clean, enabled: true, baseUrl: 'https://api.openai.com/v1',
    model: 'gpt-4o', apiKey: ''
  })
}

// 保存所有设置
async function saveAll() {
  saving.value = true
  try {
    // settingsStore.saveSettings() 会写 localStorage 和 /api/settings；
    // 只有这里显式提交 providers，切主题/配对等自动保存不会误覆盖后端模型配置。
    const ok = await settingsStore.saveSettings({ syncProviders: true })
    await settingsStore.syncProvidersFromBackend()
    await loadProviderSelfCheck()
    showToast(ok ? 'success' : 'error', ok ? '保存成功' : '已保存到本机，但同步后端失败，请检查连接')
  } catch {
    showToast('error', '保存失败，请重试')
  } finally {
    saving.value = false
  }
}

async function clearMemory() {
  try {
    const r = await settingsStore.apiFetch('/memory', { method: 'DELETE' })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    memories.value = []
    showToast('success', '记忆已清除')
  } catch (e) {
    console.error('清除记忆失败:', e)
    showToast('error', '清除失败，请确认后端已连接')
  }
}

function goBack() {
  router.push('/')
}

// 项目管理
const newProjectName = ref('')
const newProjectPath = ref('')

async function addNewProject() {
  const name = newProjectName.value.trim()
  const path = newProjectPath.value.trim()
  if (!name || !path) {
    showToast('error', '请填写项目名称和路径')
    return
  }
  const ok = await confirmDialog(
    `确认添加项目「${name}」？\n路径：${path}\nPomeloZ 将能访问此目录下的文件，请确认路径可信。`,
    '添加项目'
  )
  if (!ok) return
  const checked = await projectStore.validateProjectPath(path)
  if (!checked.ok) {
    showToast('error', checked.error || '项目路径校验失败')
    return
  }
  projectStore.addProject(name, checked.path || path)
  newProjectName.value = ''
  newProjectPath.value = ''
  showToast('success', '项目已添加')
}

function resetChatForProjectChange() {
  chatStore.clearMessages()
  chatStore.setStreaming(false)
  chatStore.setTask(null)
}

function switchProject(id: string) {
  if (id === projectStore.currentProjectId) return
  projectStore.switchProject(id)
  resetChatForProjectChange()
}

async function removeProject(id: string) {
  const target = projectStore.projects.find(p => p.id === id)
  if (!await confirmDialog(
    `删除项目「${target?.name || id}」？只会移除项目入口，历史对话仍会保留。`,
    '删除项目'
  )) return
  const wasCurrent = projectStore.currentProjectId === id
  projectStore.removeProject(id)
  if (wasCurrent) resetChatForProjectChange()
  showToast('success', '项目已删除')
}

const modes = [
  { value: 'cloud' as const, label: '云端' },
  { value: 'local' as const, label: '本地' },
  { value: 'hybrid' as const, label: '混合' },
]

const modeHints: Record<string, string> = {
  cloud: '所有任务使用云端模型，需要 API Key',
  local: '所有任务使用本地 Ollama 模型，无需联网',
  hybrid: '按任务类型自动路由，规划用云端，审查用本地',
}

const safetyLevels = [
  { value: 'strict' as const, label: '始终询问' },
  { value: 'normal' as const, label: '按需确认' },
  { value: 'relaxed' as const, label: '全部允许' },
]

const safetyLabelMap: Record<string, string> = {
  strict: '始终询问',
  normal: '按需确认',
  relaxed: '全部允许',
}

const safetyDescMap: Record<string, string> = {
  strict: '在本地电脑上改文件或执行命令始终询问。只读操作不打扰；写入/编辑文件、执行命令、代码编排和自定义工具都需要你逐次确认。',
  normal: '只针对有风险的操作进行询问。项目内改文件自动执行；Shell 命令、项目外路径、代码编排和自定义工具仍会询问。',
  relaxed: '不受限制地改文件、执行命令和运行工具。不再逐次确认普通操作，包括自定义工具；但格式化磁盘、批量删除系统目录、关机等极端危险命令仍会最后确认。请只在完全信任当前任务时开启。',
}

async function selectSafetyLevel(level: 'strict' | 'normal' | 'relaxed') {
  if (level === settingsStore.safetyLevel || settingsStore.safetyApplying) return
  if (level === 'relaxed') {
    const ok = await confirmDialog(
      '开启「全部允许」后，AI 不再逐次向你确认：可直接修改电脑上任意位置的文件、执行 Shell 命令、运行代码编排和自定义工具。\n\n格式化磁盘、批量删除系统目录、关机等极端危险命令仍会最后确认。请只在完全信任当前任务时开启。',
      '开启全部允许？'
    )
    if (!ok) return
  }
  try {
    await settingsStore.applySafetyPreset(level)
    showToast('success', `已切换为「${safetyLabelMap[level]}」`)
  } catch (e) {
    showToast('error', errorMessage(e) || '切换失败，请确认后端已连接')
  }
}

// ========== 系统监控 ==========
const monitorErrors = ref<MonitorErrorItem[]>([])
const monitorStats = ref<MonitorStats | null>(null)

async function loadMonitor() {
  try {
    const [e, s] = await Promise.all([
      settingsStore.apiFetch('/api/monitor/errors?limit=20'),
      settingsStore.apiFetch('/api/monitor/stats'),
    ])
    if (e.ok) monitorErrors.value = (await e.json()).errors || []
    if (s.ok) monitorStats.value = await s.json()
  } catch {}
}

async function clearMonitorLogs() {
  try {
    await settingsStore.apiFetch('/api/monitor/logs', { method: 'DELETE' })
    monitorErrors.value = []
    monitorStats.value = null
    showToast('success', '监控日志已清空')
  } catch {
    showToast('error', '清空失败')
  }
}

function formatTime(ts: number) {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  return `${d.getMonth()+1}/${d.getDate()} ${d.getHours()}:${String(d.getMinutes()).padStart(2,'0')}`
}

// ========== 系统提示词 ==========
const customPrompt = ref('')

async function loadPrompt() {
  try {
    const r = await settingsStore.apiFetch('/api/settings/system-prompt')
    if (r.ok) customPrompt.value = (await r.json()).prompt || ''
  } catch {}
}

async function savePrompt() {
  try {
    await settingsStore.apiFetch('/api/settings/system-prompt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: customPrompt.value }),
    })
    showToast('success', '提示词已保存，新对话生效')
  } catch {
    showToast('error', '保存失败')
  }
}

// ========== 自定义工具 ==========
const customTools = ref<CustomToolItem[]>([])

async function loadCustomTools() {
  try {
    const r = await settingsStore.apiFetch('/api/settings/custom-tools')
    if (r.ok) customTools.value = (await r.json()).tools || []
  } catch {}
}

function addCustomTool() {
  customTools.value.push({ name: '', description: '', code: '', enabled: true })
}

async function saveCustomTools() {
  try {
    const hasCode = customTools.value.some((t) => String(t.code || '').trim())
    if (hasCode) {
      const ok = await confirmDialog(
        '自定义工具保存的是可执行 Python 代码，AI 调用时会请求你确认。请只保存你信任的代码，确认保存？',
        '保存自定义工具'
      )
      if (!ok) return
    }
    const r = await settingsStore.apiFetch('/settings/custom-tools', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tools: customTools.value, confirm: hasCode }),
    })
    if (!r.ok) {
      const data = await r.json().catch(() => ({}))
      throw new Error(data.detail || `HTTP ${r.status}`)
    }
    showToast('success', '工具已保存，新对话生效')
  } catch (e) {
    showToast('error', '保存失败: ' + (errorMessage(e) || '请重试'))
  }
}

// 切换页面时加载对应数据
watch(currentPage, (page) => {
  if (page === 'safety') loadProjectRoots()
  if (page === 'monitor') loadMonitor()
  if (page === 'prompt') loadPrompt()
  if (page === 'custom_tools') loadCustomTools()
})
</script>

<style scoped>
/* ========== 设置页 - Zafiro 风格 列表+详情页 ========== */

.settings-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--pomelo-bg);
}

/* 顶部栏 */
.settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 16px;
  background: transparent;
}

.settings-header__back {
  width: 40px;
  height: 40px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--pomelo-surface-high);
  border: none;
  color: var(--pomelo-text);
  cursor: pointer;
  border-radius: var(--pomelo-radius-full);
  transition: var(--pomelo-transition);
}

.settings-header__back:hover {
  background: var(--pomelo-surface-highest);
}

.settings-header__title {
  font-size: 28px;
  font-weight: 700;
  margin: 0;
  color: var(--pomelo-text);
}

/* 内容区 */
.settings-content {
  flex: 1;
  overflow-y: auto;
  padding: 8px 16px 40px;
}

/* 分组标签 */
.settings-group__label {
  font-size: var(--pomelo-fs-sm);
  font-weight: 500;
  color: var(--pomelo-text-tertiary);
  margin: 20px 4px 8px;
  padding-left: 4px;
}

.settings-group__label:first-child {
  margin-top: 8px;
}

/* 分组卡片 */
.settings-card {
  background: var(--pomelo-surface-high);
  border-radius: var(--pomelo-radius-lg);
  overflow: hidden;
  border: 1px solid var(--pomelo-border);
}

/* 设置项 */
.settings-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  cursor: pointer;
  transition: var(--pomelo-transition);
}

.settings-item:hover {
  background: var(--pomelo-surface-highest);
}

.settings-item__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 0;
}

.settings-item__title {
  display: block;
  font-size: var(--pomelo-fs-base);
  font-weight: 500;
  color: var(--pomelo-text);
  line-height: 1.4;
}

.settings-item__subtitle {
  display: block;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  margin-top: 2px;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.settings-item__arrow {
  color: var(--pomelo-text-tertiary);
  flex-shrink: 0;
  margin-left: 8px;
}

/* 分隔线 */
.settings-divider {
  height: 1px;
  background: var(--pomelo-border);
  margin: 0 16px;
}

/* 详情区 */
.detail-section {
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-bottom: 16px;
}

.detail-label {
  font-size: var(--pomelo-fs-sm);
  font-weight: 500;
  color: var(--pomelo-text-secondary);
}

.detail-hint {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  margin: 0;
}

.detail-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.detail-btn {
  padding: 8px 16px;
  background: var(--pomelo-primary-container);
  border: 1px solid var(--pomelo-primary);
  border-radius: var(--pomelo-radius-md);
  font-size: var(--pomelo-fs-sm);
  font-weight: 500;
  color: var(--pomelo-primary);
  cursor: pointer;
  transition: var(--pomelo-transition);
}

.detail-btn:hover {
  background: var(--pomelo-primary);
  color: var(--pomelo-on-primary);
}

.detail-btn--danger {
  background: var(--pomelo-error-container);
  border-color: var(--pomelo-error);
  color: var(--pomelo-error);
}

.detail-btn--danger:hover {
  background: var(--pomelo-error);
  color: white;
}

.connection-result {
  font-size: var(--pomelo-fs-xs);
}

.connection-result.success {
  color: var(--pomelo-success);
}

.connection-result.error {
  color: var(--pomelo-error);
}

.qr-section {
  margin-bottom: 20px; text-align: center;
  padding: 20px;
  background: color-mix(in srgb, var(--pomelo-primary) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--pomelo-primary) 20%, transparent);
  border-radius: var(--pomelo-radius-md);
}

/* 设置列表内联二维码 */
.settings-qr-inline {
  padding: 16px; text-align: center;
  display: flex; flex-direction: column; align-items: center;
  background: color-mix(in srgb, var(--pomelo-primary) 6%, transparent);
  border-radius: var(--pomelo-radius-sm); margin: 4px 0;
}
.settings-qr-inline__img {
  width: 160px; height: 160px; background: #fff; border-radius: var(--pomelo-radius-sm);
}
.settings-qr-inline__hint {
  color: #888; font-size: var(--pomelo-fs-xs); margin-top: 8px;
}
.settings-qr-inline__code {
  margin-top: 6px;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
}
.settings-qr-inline__code b {
  color: var(--pomelo-primary);
  font-size: var(--pomelo-fs-base);
  letter-spacing: 2px;
  font-variant-numeric: tabular-nums;
}
.qr-section h3 { color: var(--pomelo-text); font-size: var(--pomelo-fs-base); margin-bottom: 4px; }
.qr-img {
  width: 180px; height: 180px;
  background: #fff; border-radius: var(--pomelo-radius-sm); margin: 10px 0;
}
.qr-url {
  color: var(--pomelo-primary); font-size: var(--pomelo-fs-sm);
  font-family: monospace;
}

/* 模式选择器 */
.mode-selector {
  display: flex;
  gap: 8px;
}

.mode-btn {
  flex: 1;
  padding: 8px 12px;
  background: var(--pomelo-surface-high);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-md);
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text-secondary);
  cursor: pointer;
  transition: var(--pomelo-transition);
  text-align: center;
}

.mode-btn.active {
  background: var(--pomelo-primary-container);
  border-color: var(--pomelo-primary);
  color: var(--pomelo-primary);
  font-weight: 500;
}

.safety-desc {
  margin-top: 12px;
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text-secondary);
  line-height: 1.6;
  padding: 12px;
  background: var(--pomelo-surface);
  border-radius: var(--pomelo-radius-md);
}

/* 添加模型按钮 */
.add-provider-btn {
  width: 100%; padding: 12px; margin: 12px 0;
  background: transparent; border: 1px dashed #555; border-radius: var(--pomelo-radius-md);
  color: #888; font-size: var(--pomelo-fs-callout); cursor: pointer;
}
.add-provider-btn:active { background: #222; }

/* Provider 块 */
.provider-block {
  margin-top: 16px;
  padding: 16px;
  background: var(--pomelo-glass-bg);
  -webkit-backdrop-filter: blur(16px) saturate(150%);
  backdrop-filter: blur(16px) saturate(150%);
  border-radius: 18px;
  border: 1px solid var(--pomelo-border);
  box-shadow: var(--pomelo-highlight-inset);
}

.provider-block__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.provider-block__name {
  font-size: var(--pomelo-fs-callout);
  font-weight: 600;
  color: var(--pomelo-text);
}

.use-btn {
  padding: 5px 13px;
  border-radius: var(--pomelo-radius-full);
  border: 1px solid color-mix(in srgb, var(--pomelo-primary) 60%, transparent);
  background: transparent;
  color: var(--pomelo-primary-light);
  font-size: var(--pomelo-fs-xs);
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}
.use-btn:hover { background: var(--pomelo-primary-container); border-color: var(--pomelo-primary); }

.current-badge {
  padding: 5px 13px;
  border-radius: var(--pomelo-radius-full);
  border: none;
  background: var(--pomelo-grad-primary);
  color: var(--pomelo-on-primary);
  font-weight: 600;
  font-size: var(--pomelo-fs-xs);
  box-shadow: var(--pomelo-shadow-primary);
  cursor: default;
}

.provider-block__fields {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin-top: 12px;
}

/* 密钥池（多 Key 轮换：显示 / 编辑 / 删除 / 添加） */
.key-pool {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  background: var(--pomelo-surface);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-md);
}
.key-pool__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.key-pool__title {
  font-size: var(--pomelo-fs-sm);
  font-weight: 600;
  color: var(--pomelo-text-secondary);
}
.key-pool__meta {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
}
.key-pool__hint {
  margin: 0;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  line-height: 1.5;
}
.key-pool__list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.key-pool__row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  background: var(--pomelo-surface-high);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-sm);
  flex-wrap: wrap;
}
.key-pool__row.is-auth_failed,
.key-pool__row.is-error {
  border-color: var(--pomelo-error);
  background: var(--pomelo-error-container);
}
.key-pool__row.is-cooling {
  border-color: var(--pomelo-warning);
}
.key-pool__row.is-pending {
  border-style: dashed;
  border-color: var(--pomelo-primary);
}
.key-pool__order {
  width: 20px;
  height: 20px;
  flex: 0 0 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  background: var(--pomelo-primary-container);
  color: var(--pomelo-primary);
  font-size: 11px;
  font-weight: 600;
}
.key-pool__masked {
  flex: 1;
  min-width: 120px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text);
  letter-spacing: 0.5px;
  word-break: break-all;
}
.key-badge {
  flex: 0 0 auto;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.5;
  background: var(--pomelo-primary-container);
  color: var(--pomelo-primary);
  white-space: nowrap;
}
.key-badge--cooling {
  background: rgba(255, 159, 10, 0.15);
  color: var(--pomelo-warning);
}
.key-badge--auth_failed,
.key-badge--error {
  background: var(--pomelo-error-container);
  color: var(--pomelo-error);
}
.key-badge--pending {
  background: var(--pomelo-surface);
  color: var(--pomelo-primary);
  border: 1px dashed var(--pomelo-primary);
}
.key-pool__row-actions {
  display: flex;
  gap: 6px;
  flex: 0 0 auto;
}
.key-chip {
  padding: 4px 10px;
  border-radius: var(--pomelo-radius-sm);
  border: 1px solid var(--pomelo-border);
  background: var(--pomelo-surface);
  color: var(--pomelo-text-secondary);
  font-size: var(--pomelo-fs-xs);
  cursor: pointer;
  transition: var(--pomelo-transition);
}
.key-chip:hover {
  border-color: var(--pomelo-primary);
  color: var(--pomelo-primary);
}
.key-chip--primary {
  background: var(--pomelo-primary);
  border-color: var(--pomelo-primary);
  color: #fff;
}
.key-chip--primary:hover {
  color: #fff;
  opacity: 0.9;
}
.key-chip--danger:hover {
  border-color: var(--pomelo-error);
  color: var(--pomelo-error);
}
.key-pool__edit-input {
  flex: 1;
  min-width: 140px;
  padding: 6px 10px;
  min-height: 32px;
}
.key-pool__empty {
  margin: 0;
  padding: 10px;
  text-align: center;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  border: 1px dashed var(--pomelo-border);
  border-radius: var(--pomelo-radius-sm);
}
.key-pool__add {
  display: flex;
  gap: 8px;
  align-items: stretch;
}
.key-pool__add-input {
  flex: 1;
  min-width: 0;
  resize: vertical;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: var(--pomelo-fs-sm);
  line-height: 1.5;
  min-height: 40px;
  padding: 8px 10px;
}
.key-pool__add-btn {
  flex: 0 0 auto;
  padding: 0 14px;
  border-radius: var(--pomelo-radius-md);
  border: 1px solid var(--pomelo-primary);
  background: var(--pomelo-primary-container);
  color: var(--pomelo-primary);
  font-size: var(--pomelo-fs-sm);
  font-weight: 600;
  cursor: pointer;
}
.key-pool__add-btn:hover {
  background: var(--pomelo-primary);
  color: #fff;
}
.key-pool__pending {
  margin: 0;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-warning);
}

/* 表单行 */
.field-row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field-hint {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  margin: 4px 0 0;
  line-height: 1.5;
}

.field-row label {
  font-size: var(--pomelo-fs-sm);
  font-weight: 500;
  color: var(--pomelo-text-secondary);
}

.field-row--switch {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  gap: 12px;
}

.field-row--switch > div:first-child {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.field-row label {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
}

.field-row--switch label {
  font-size: var(--pomelo-fs-callout);
  color: var(--pomelo-text-secondary);
}

.field-input {
  padding: 10px 14px;
  min-height: 40px;
  background: var(--pomelo-surface);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-md);
  font-size: var(--pomelo-fs-callout);
  color: var(--pomelo-text);
  outline: none;
  transition: var(--pomelo-transition);
  box-sizing: border-box;
}

.field-input:focus {
  border-color: var(--pomelo-primary);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--pomelo-primary) 15%, transparent);
}

.field-input:focus {
  border-color: var(--pomelo-primary);
  box-shadow: 0 0 0 2px var(--pomelo-primary-container);
}

/* 开关 */
.switch {
  position: relative;
  display: inline-block;
  width: 44px;
  height: 26px;
  flex-shrink: 0;
}

.switch input {
  opacity: 0;
  width: 0;
  height: 0;
}

.slider {
  position: absolute;
  cursor: pointer;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background-color: var(--pomelo-surface-highest);
  transition: 0.2s;
  border-radius: 26px;
  border: 1px solid var(--pomelo-border);
}

.slider:before {
  position: absolute;
  content: "";
  height: 20px;
  width: 20px;
  left: 2px;
  bottom: 2px;
  background-color: var(--pomelo-text-tertiary);
  transition: 0.2s;
  border-radius: 50%;
}

.switch input:checked + .slider {
  background-color: var(--pomelo-primary);
  border-color: var(--pomelo-primary);
}

.switch input:checked + .slider:before {
  transform: translateX(18px);
  background-color: white;
}

/* 项目列表 */
.project-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  background: var(--pomelo-surface-high);
  border-radius: var(--pomelo-radius-md);
  margin-bottom: 8px;
}

.project-row__info {
  flex: 1;
  cursor: pointer;
  min-width: 0;
}

.project-row__name {
  display: block;
  font-size: var(--pomelo-fs-callout);
  font-weight: 500;
  color: var(--pomelo-text-secondary);
  margin-bottom: 2px;
}

.project-row__name.active {
  color: var(--pomelo-primary);
  font-weight: 600;
}

.project-row__path {
  display: block;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-row__delete {
  width: 30px;
  height: 30px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: none;
  color: var(--pomelo-text-tertiary);
  cursor: pointer;
  border-radius: var(--pomelo-radius-sm);
  transition: var(--pomelo-transition);
  flex-shrink: 0;
  margin-left: 8px;
}

.project-row__delete:hover {
  background: var(--pomelo-error-container);
  color: var(--pomelo-error);
}

/* 添加项目 */
.path-input-row {
  display: flex;
  gap: 8px;
}
.path-input-row .field-input {
  flex: 1;
}
.browse-btn {
  white-space: nowrap;
}
.browser-overlay {
  position: fixed;
  top: 0; left: 0; right: 0; bottom: 0;
  background: rgba(0,0,0,0.5);
  z-index: 2000;
  display: flex;
  align-items: center;
  justify-content: center;
}
.browser-modal {
  background: var(--pomelo-surface);
  border-radius: var(--pomelo-radius-md);
  width: 90%;
  max-width: 400px;
  max-height: 70vh;
  display: flex;
  flex-direction: column;
}
.browser-modal__header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid var(--pomelo-border);
  font-weight: 600;
}
.browser-modal__path {
  padding: 8px 16px;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-secondary);
  word-break: break-all;
}
.browser-modal__list {
  flex: 1;
  overflow-y: auto;
  padding: 8px 0;
}
.browser-item {
  padding: 10px 16px;
  cursor: pointer;
  font-size: var(--pomelo-fs-callout);
}
.browser-item:active {
  background: var(--pomelo-surface-high);
}
.browser-empty {
  padding: 20px;
  text-align: center;
  color: var(--pomelo-text-secondary);
}
.browser-modal__footer {
  padding: 12px 16px;
  border-top: 1px solid var(--pomelo-border);
  text-align: right;
}
.add-project {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--pomelo-border);
}

/* 保存按钮 */
.mem-input {
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--pomelo-border, #333);
  border-radius: var(--pomelo-radius-sm);
  background: transparent;
  color: inherit;
  font-size: var(--pomelo-fs-callout);
}
.settings-actions {
  margin-top: 24px;
  padding: 0 4px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.save-btn {
  width: 100%;
  padding: 14px;
  background: var(--pomelo-primary);
  border: none;
  border-radius: var(--pomelo-radius-lg);
  font-size: 16px;
  font-weight: 600;
  color: var(--pomelo-on-primary);
  cursor: pointer;
  transition: var(--pomelo-transition);
  box-shadow: 0 4px 16px rgba(168, 200, 88, 0.3);
}

.save-btn:hover:not(:disabled) {
  background: var(--pomelo-primary-dark);
  transform: translateY(-1px);
  box-shadow: 0 6px 20px rgba(168, 200, 88, 0.4);
}

.save-btn:active:not(:disabled) {
  transform: translateY(0);
}

.save-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.save-btn.saving {
  opacity: 0.8;
}

/* 保存提示 Toast */
.save-toast {
  position: fixed;
  bottom: 40px;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 20px;
  border-radius: var(--pomelo-radius-lg);
  font-size: var(--pomelo-fs-callout);
  font-weight: 500;
  z-index: var(--pomelo-z-overlay);
  box-shadow: var(--pomelo-shadow-lg);
}

.save-toast.success {
  background: var(--pomelo-success);
  color: white;
}

.save-toast.error {
  background: var(--pomelo-error);
  color: white;
}

.toast-enter-active,
.toast-leave-active {
  transition: all 0.3s ease;
}

.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateX(-50%) translateY(20px);
}

/* 版本信息 */
.settings-version {
  text-align: center;
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
  margin-top: 20px;
}

/* 响应式 */
@media (max-width: 640px) {
  .settings-header__title {
    font-size: 24px;
  }

  .settings-content {
    padding: 8px 12px 40px;
  }

  .settings-item {
    padding: 12px 14px;
  }

  .settings-item__title {
    font-size: var(--pomelo-fs-callout);
  }
}

/* 错误日志 */
.error-log-item {
  padding: 10px 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  border-bottom: 1px solid var(--pomelo-border);
}
.error-log-type {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-error);
  font-weight: 600;
}
.error-log-msg {
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text);
  word-break: break-all;
}
.error-log-time {
  font-size: var(--pomelo-fs-xs);
  color: var(--pomelo-text-tertiary);
}

/* 系统提示词 textarea */
.prompt-textarea {
  width: 100%;
  min-height: 120px;
  padding: 12px;
  background: var(--pomelo-surface);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-md);
  color: var(--pomelo-text);
  font-size: var(--pomelo-fs-callout);
  font-family: inherit;
  resize: vertical;
  outline: none;
  box-sizing: border-box;
}
.prompt-textarea:focus {
  border-color: var(--pomelo-primary);
}
.code-textarea {
  font-family: monospace;
  font-size: var(--pomelo-fs-sm);
  min-height: 100px;
}

/* 自定义工具 */
.custom-tool-block {
  padding: 16px;
  background: var(--pomelo-surface-high);
  border-radius: var(--pomelo-radius-md);
  border: 1px solid var(--pomelo-border);
  margin-bottom: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.custom-tool__header {
  display: flex;
  align-items: center;
  gap: 8px;
}
.tool-name-input {
  flex: 1;
  min-width: 0;
  font-family: monospace;
}
.provider-check {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  margin-bottom: 12px;
  border-radius: var(--pomelo-radius-sm, 10px);
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.35);
  font-size: var(--pomelo-fs-sm, 13px);
}
.provider-check--ok {
  color: #15803d;
  background: rgba(34, 197, 94, 0.12);
  border-color: rgba(34, 197, 94, 0.35);
}
.provider-check__item--error { color: #dc2626; }
.provider-check__item--warning { color: #b45309; }

/* ── 版本与更新 ── */
.update-note {
  margin: 0 0 12px;
  font-size: var(--pomelo-fs-sm, 13px);
  color: var(--pomelo-text-secondary, var(--pomelo-text-tertiary));
  line-height: 1.55;
}
.update-note--warn {
  padding: 10px 12px;
  border-radius: var(--pomelo-radius-sm, 10px);
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.35);
  color: #b45309;
}
.update-version { padding: 4px 14px; }
.update-version__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 0;
  font-size: var(--pomelo-fs-sm, 13px);
  color: var(--pomelo-text-secondary, var(--pomelo-text-tertiary));
}
.update-version__row + .update-version__row { border-top: 1px solid var(--pomelo-border, rgba(128, 128, 128, 0.15)); }
.update-version__row b { color: var(--pomelo-text); font-weight: 600; text-align: right; }
.update-source { padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.update-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.update-actions-card { padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.update-actions-card .detail-btn--primary {
  background: var(--pomelo-primary);
  border-color: var(--pomelo-primary);
  color: var(--pomelo-on-primary, #fff);
}
.detail-btn:disabled { opacity: 0.5; }
.update-result { padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; }
.update-result__title { font-size: var(--pomelo-fs-sm, 13px); font-weight: 600; }
.update-result__line {
  font-size: var(--pomelo-fs-xs, 12px);
  color: var(--pomelo-text-secondary, var(--pomelo-text-tertiary));
  line-height: 1.55;
  word-break: break-word;
}
.update-result__notes { white-space: pre-wrap; }
.update-progress {
  margin: 0;
  font-size: var(--pomelo-fs-xs, 12px);
  color: var(--pomelo-primary);
  line-height: 1.55;
}
.update-backup {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 14px;
}
.update-backup + .update-backup { border-top: 1px solid var(--pomelo-border, rgba(128, 128, 128, 0.15)); }
.update-backup__info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.update-backup__label { font-size: var(--pomelo-fs-sm, 13px); font-weight: 500; word-break: break-word; }
.update-backup__meta {
  font-size: var(--pomelo-fs-xs, 12px);
  color: var(--pomelo-text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.update-backup__btn { flex-shrink: 0; }
</style>

<style scoped>
/* ========== 视觉升级覆盖层（后置，覆盖前面同名规则） ========== */
.settings-view {
  background: transparent;
}

.settings-header {
  padding: 14px 18px 10px;
}

.settings-header__back {
  background: var(--pomelo-glass-bg);
  border: 1px solid var(--pomelo-glass-border);
  -webkit-backdrop-filter: blur(16px) saturate(160%);
  backdrop-filter: blur(16px) saturate(160%);
  transition: border-color 0.18s ease, color 0.18s ease, background 0.18s ease;
}

.settings-header__back:hover {
  background: var(--pomelo-primary-container);
  border-color: color-mix(in srgb, var(--pomelo-primary) 55%, transparent);
  color: var(--pomelo-primary-light);
}

.settings-header__title {
  font-size: 24px;
  font-weight: 700;
  letter-spacing: 0.3px;
}

.settings-content {
  padding: 6px 18px 48px;
}

.settings-group__label {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 22px 2px 9px;
  padding-left: 0;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 1.2px;
  color: var(--pomelo-text-tertiary);
}

.settings-group__label::before {
  content: '';
  width: 3px;
  height: 12px;
  border-radius: 2px;
  background: var(--pomelo-grad-primary);
}

.settings-group__label:first-child {
  margin-top: 10px;
}

.settings-card {
  background: var(--pomelo-glass-bg);
  -webkit-backdrop-filter: blur(16px) saturate(150%);
  backdrop-filter: blur(16px) saturate(150%);
  border: 1px solid var(--pomelo-border);
  border-radius: 18px;
  box-shadow: var(--pomelo-highlight-inset);
}

.settings-item {
  padding: 15px 16px;
}

.settings-item:hover {
  background: var(--pomelo-bg-soft);
}

.settings-item__title {
  font-size: 15px;
  font-weight: 600;
}

.settings-item__subtitle {
  font-size: 12px;
  color: var(--pomelo-text-tertiary);
  margin-top: 3px;
}

.settings-item__arrow {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  padding: 5px;
  box-sizing: border-box;
  border-radius: 50%;
  background: var(--pomelo-bg-soft);
  color: var(--pomelo-text-tertiary);
  transition: background 0.18s ease, color 0.18s ease;
}

.settings-item:hover .settings-item__arrow {
  background: var(--pomelo-primary-container);
  color: var(--pomelo-primary-light);
}

.settings-divider {
  height: 1px;
  margin: 0 16px 0 16px;
  background: color-mix(in srgb, var(--pomelo-border) 70%, transparent);
}

.switch input:checked + .slider {
  background: var(--pomelo-grad-primary);
  border-color: transparent;
  box-shadow: var(--pomelo-shadow-primary);
}

.settings-version {
  margin-top: 24px;
  letter-spacing: 0.4px;
}

@media (max-width: 640px) {
  .settings-header {
    padding: 12px 14px 8px;
  }

  .settings-header__title {
    font-size: 22px;
  }

  .settings-content {
    padding: 6px 14px calc(24px + var(--pomeloz-inset-bottom, env(safe-area-inset-bottom, 0px)));
  }
}

/* ===== 主题色选择器（设置 → 外观） ===== */
.accent-picker {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 6px;
  padding: 2px 12px 14px;
}

.accent-swatch {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  min-width: 56px;
  padding: 8px 6px;
  border-radius: 14px;
  background: transparent;
  color: var(--pomelo-text-secondary);
  font-family: inherit;
  font-size: 12px;
  line-height: 1.2;
  transition: background 0.18s ease, color 0.18s ease, transform 0.18s ease;
}

.accent-swatch:hover {
  background: var(--pomelo-bg-soft);
}

.accent-swatch:active {
  transform: scale(0.96);
}

.accent-swatch__dot {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--pomelo-on-primary, #fff);
  border: 2px solid transparent;
  box-sizing: border-box;
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22), inset 0 1px 0 rgba(255, 255, 255, 0.28);
  transition: box-shadow 0.18s ease, transform 0.18s ease, border-color 0.18s ease;
}

.accent-swatch.is-active {
  color: var(--pomelo-text);
  font-weight: 600;
}

.accent-swatch.is-active .accent-swatch__dot {
  border-color: var(--pomelo-surface-card);
  box-shadow: 0 0 0 2px var(--pomelo-primary), 0 6px 16px color-mix(in srgb, var(--pomelo-primary) 40%, transparent);
  transform: scale(1.06);
}

.accent-swatch__name {
  white-space: nowrap;
}
</style>
