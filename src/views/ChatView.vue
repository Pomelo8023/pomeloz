<template>
  <div class="chat-view">
    <!-- 聊天记录侧边栏 -->
    <ChatHistoryDrawer
      :visible="drawerVisible"
      :current-chat-id="currentChatId"
      @close="drawerVisible = false"
      @select="handleSelectChat"
      @new="handleNewChat"
      @renamed="handleChatRenamed"
    />

    <!-- 前端换了新构建（改了界面/修了 bug），老页面不会自己加载，提示刷一下 -->
    <div v-if="staleBuild" class="build-banner" @click="reloadForBuild">
      <span>前端已更新</span>
      <span class="build-banner__cta">点此刷新</span>
    </div>

    <!-- 极简顶部栏 -->
    <header class="chat-header">
      <button class="chat-header__icon-btn" title="消息记录" @click="drawerVisible = true">
        <PomeloIcon name="panel-left" :size="22" />
        <!-- 有事等我的时候，不打开抽屉也要看得见 -->
        <span v-if="pendingApprovalCount > 0" class="chat-header__badge">{{ pendingApprovalCount }}</span>
      </button>

      <!-- 顶部标题 = 当前这条对话的历史标题（照豆包来），项目在输入区「选择项目」里切 -->
      <div class="chat-header__center">
        <h1 class="chat-header__title" :title="headerTitle">{{ headerTitle }}</h1>
        <span class="chat-header__status" :class="{ connected: chatStore.isConnected }">
          {{ currentModel }} · {{ chatStore.isConnected ? '已连接' : '重连中...' }}
        </span>
      </div>

      <button
        class="chat-header__icon-btn"
        title="更多"
        :class="{ 'is-open': showHeaderMenu }"
        @click="showHeaderMenu = !showHeaderMenu"
      >
        <PomeloIcon name="menu" :size="22" />
      </button>

      <!-- 三道杠的落点：设置 / 项目管理 / 导出下载 -->
      <transition name="fade">
        <div v-if="showHeaderMenu" class="header-menu">
          <button class="header-menu__item" @click="showHeaderMenu = false; goSettings()">
            <PomeloIcon name="settings" :size="18" />
            <span>设置</span>
          </button>
          <button class="header-menu__item" @click="showHeaderMenu = false; goProjects()">
            <PomeloIcon name="folder" :size="18" />
            <span>项目管理</span>
          </button>
          <button class="header-menu__item" @click="showHeaderMenu = false; goDownload()">
            <PomeloIcon name="download" :size="18" />
            <span>导出下载</span>
          </button>
        </div>
      </transition>
    </header>

    <!-- 消息列表 -->
    <div ref="messagesContainer" class="chat-messages" @scroll="onScroll">
      <!-- 空状态：工作台 -->
      <div v-if="chatStore.messages.length === 0" class="chat-empty">
        <div class="hero">
          <div class="hero__eyebrow"><span class="hero__spark"></span>PomeloZ · 你的 AI 全栈搭子</div>
          <div class="chat-empty__logo-wrap">
            <span class="hero__halo" aria-hidden="true"></span>
            <img src="@/assets/logo.svg" alt="PomeloZ" class="chat-empty__logo" />
          </div>
          <h2>{{ greeting }}，<span class="hero__accent">想做点什么？</span></h2>
          <p class="hero__sub">一句话说需求，从写代码、跑测试到打包成能用的成品</p>
        </div>

        <div class="workbench">
          <div class="quick-grid">
            <button class="quick-card quick-card--game" @click="sendSuggestion('帮我做一个能在手机上玩的竖屏小游戏，带计分和重新开始，并打包成 APK')">
              <span class="quick-card__icon"><PomeloIcon name="play" :size="19" /></span>
              <span class="quick-card__body">
                <span class="quick-card__title">做个小游戏</span>
                <span class="quick-card__desc">从玩法到 APK 一条龙</span>
              </span>
              <PomeloIcon class="quick-card__arrow" name="chevron-right" :size="15" />
            </button>
            <button class="quick-card quick-card--web" @click="sendSuggestion('帮我做一个单文件 HTML 网页小工具（番茄钟），双击就能用')">
              <span class="quick-card__icon"><PomeloIcon name="grid" :size="19" /></span>
              <span class="quick-card__body">
                <span class="quick-card__title">做个网页工具</span>
                <span class="quick-card__desc">单文件 HTML，双击可用</span>
              </span>
              <PomeloIcon class="quick-card__arrow" name="chevron-right" :size="15" />
            </button>
            <button class="quick-card quick-card--bug" @click="sendSuggestion('帮我检查这个项目，找出并修复潜在的 bug，修完跑一遍测试')">
              <span class="quick-card__icon"><PomeloIcon name="search" :size="19" /></span>
              <span class="quick-card__body">
                <span class="quick-card__title">找 bug 修代码</span>
                <span class="quick-card__desc">定位问题，修完自动回归</span>
              </span>
              <PomeloIcon class="quick-card__arrow" name="chevron-right" :size="15" />
            </button>
            <button class="quick-card quick-card--test" @click="sendSuggestion('帮我给这个项目的核心模块补一套单元测试，并运行确认全部通过')">
              <span class="quick-card__icon"><PomeloIcon name="check" :size="19" /></span>
              <span class="quick-card__body">
                <span class="quick-card__title">写测试跑一遍</span>
                <span class="quick-card__desc">给核心逻辑补上安全网</span>
              </span>
              <PomeloIcon class="quick-card__arrow" name="chevron-right" :size="15" />
            </button>
          </div>

          <button
            v-if="projectStore.currentProject"
            class="current-project"
            @click="goProjects()"
          >
            <span class="current-project__icon"><PomeloIcon name="folder" :size="18" /></span>
            <span class="current-project__body">
              <span class="current-project__label">当前项目</span>
              <span class="current-project__name">{{ projectStore.currentProject.name }}</span>
              <span class="current-project__path">{{ projectStore.currentProject.path }}</span>
            </span>
            <span class="current-project__action">切换<PomeloIcon name="chevron-right" :size="14" /></span>
          </button>
        </div>
      </div>

      <!-- 加载更早 -->
      <div
        v-if="chatStore.messages.length > 0 && hasEarlierMessages"
        class="load-earlier"
        :class="{ loading: chatStore.loadingHistory }"
        @click="loadEarlier"
      >
        {{ chatStore.loadingHistory ? '正在加载…' : '加载更早的对话' }}
      </div>

      <!-- 消息 -->
      <template v-for="(group, idx) in groupedMessages" :key="idx">
        <!-- 普通消息 -->
        <div
          v-if="group.type === 'message' && !group.hide"
          class="message message-enter"
          :class="`message--${group.message.role}`"
        >
          <!-- 用户消息 -->
          <div v-if="group.message.role === 'user'" class="message__bubble message__bubble--user">
            <div v-if="group.message.images?.length" class="message__images">
              <img
                v-for="(src, i) in group.message.images"
                :key="i"
                :src="absImageUrl(src)"
                class="message__image"
                alt="图片"
                @click="previewImage(absImageUrl(src))"
              />
            </div>
            <span v-if="group.message.content">{{ group.message.content }}</span>
            <span v-if="group.message.sendStatus === 'sending'" class="message__send-state">发送中…</span>
            <button
              v-else-if="group.message.sendStatus === 'failed'"
              class="message__send-retry"
              @click="retryFailedMessage(group.message)"
            >
              发送失败，点此重试
            </button>
          </div>

          <!-- AI 消息 -->
          <div v-else-if="group.message.role === 'assistant'" class="message__assistant" :class="{ 'is-intermediate': group.intermediate }">
            <div class="message__bubble message__bubble--assistant">
              <!-- 思考中等待动画 -->
              <!-- 思考指示器（折叠式） -->
              <details v-if="group.message.thinking || (deepThinking && group.message.status === 'streaming' && !group.message.content)" class="thinking-block" :open="group.message.status === 'streaming' && !!group.message.thinking">
                <summary class="thinking-summary">
                  <template v-if="group.message.status === 'streaming' && !group.message.content && !group.message.thinking">
                    <span style="display:inline-flex;align-items:center;gap:6px;">
                      思考中
                      <span class="thinking-dot" style="display:inline-block;width:5px;height:5px;"></span>
                      <span class="thinking-dot" style="display:inline-block;width:5px;height:5px;animation-delay:-0.32s;"></span>
                      <span class="thinking-dot" style="display:inline-block;width:5px;height:5px;animation-delay:-0.16s;"></span>
                    </span>
                  </template>
                  <template v-else-if="group.message.status === 'streaming' && !group.message.content">
                    思考中...
                  </template>
                  <template v-else>
                    已思考（用时 {{ Math.max(1, Math.round(((group.message.thinkingEndAt || Date.now()) - (group.message.thinkingStartedAt || Date.now())) / 1000)) }} 秒）
                  </template>
                </summary>
                <div v-if="group.message.thinking" class="thinking-block__text">{{ group.message.thinking }}</div>
              </details>
              <!-- 不开深度思考时的等待动画 -->
              <div v-if="!deepThinking && group.message.status === 'streaming' && !group.message.content && !group.message.thinking" class="message__thinking">
                <span style="font-size: var(--pomelo-fs-callout);color:var(--pomelo-text-secondary);margin-right:8px;">思考中</span>
                <span class="thinking-dot"></span>
                <span class="thinking-dot"></span>
                <span class="thinking-dot"></span>
              </div>
              <div v-if="group.message.content && group.message.status !== 'error'" class="message__text markdown-body" v-html="debouncedRender(group.message)"></div>
            </div>
            <!-- 本次改动记录：小状态框（未修改 / 修改了 N 个文件），点开看明细 -->
            <ChangeSummaryCard
              v-if="group.message.status === 'done' && !group.intermediate && editSummaryOf(group.message)"
              :summary="editSummaryOf(group.message)!"
            />
            <!-- 出错：一张正经的失败卡片，说清发生了什么 + 给一个能点的重试 -->
            <div v-if="group.message.status === 'error'" class="message__error">
              <div class="message__error-head">
                <PomeloIcon name="alert" :size="18" class="message__error-icon" />
                <span class="message__error-title">这条没跑通</span>
              </div>
              <p class="message__error-reason">{{ errorReason(group.message.content) }}</p>
              <div class="message__error-actions">
                <button class="message__error-btn message__error-btn--primary" @click="retryLastMessage">
                  <PomeloIcon name="refresh" :size="15" />
                  重试这条
                </button>
                <button class="message__error-btn" @click="copyMessage(group.message.content)">复制原因</button>
              </div>
            </div>
            <!-- 消息操作栏 - 底部
                 只在"这一轮真的结束时"出现：中间步骤（后面还跟着工具调用）不显示，
                 流式输出过程中也不显示，否则每句"我来创建这个文件"下面都挂一排按钮 -->
            <div
              v-if="group.message.status !== 'streaming' && group.message.status !== 'error' && group.message.content && !group.intermediate && !chatStore.isStreaming"
              class="message__actions"
            >
              <button class="action-btn" title="复制" @click="copyMessage(stripChangeRecordText(group.message.content))">
                <PomeloIcon name="copy" :size="16" />
              </button>
              <button class="action-btn" title="点赞" :class="{ active: group.message.rating === 'up' }" @click="rateMessage(group.message, 'up')">
                <PomeloIcon name="thumb-up" :size="16" />
              </button>
              <button class="action-btn" title="点踩" :class="{ active: group.message.rating === 'down' }" @click="rateMessage(group.message, 'down')">
                <PomeloIcon name="thumb-down" :size="16" />
              </button>
              <button class="action-btn" title="本题运行详情" @click="openTrace">
                <PomeloIcon name="clock" :size="16" />
              </button>
              <button class="action-btn" title="重新生成" @click="regenerate">
                <PomeloIcon name="refresh" :size="16" />
              </button>
            </div>
          </div>

          <!-- 系统消息 -->
          <div v-else-if="group.message.role === 'system'" class="message__system">
            {{ group.message.content }}
          </div>

          <!-- ask_user 选择结果：弹窗作答后只在聊天里留一条轻量记录 -->
          <div
            v-else-if="group.message.role === 'question' && group.message.question"
            class="message__question-record"
          >
            <span class="message__question-record-mark" aria-hidden="true">✓</span>
            <span>{{ questionRecordLabel(group.message.question) }}</span>
          </div>
        </div>

        <!-- 工具调用组 - 合并显示 -->
        <div v-else-if="group.type === 'tool_group' && !group.hide" class="message message--tool">
          <div class="tool-group" :class="{ running: group.tools!.some(t => t.toolStatus === 'running') }">
            <div class="tool-group__header" @click="toggleTool(group.groupId!)">
              <span class="tool-group__title" v-html="toolSummaryHtml(group.tools!)"></span>
              <span class="tool-group__status" :class="{ 'is-denied': group.tools!.some(t => t.toolStatus === 'denied'), 'is-cancelled': group.tools!.some(t => t.toolStatus === 'cancelled') }">
                {{ group.tools!.every(t => t.toolStatus === 'success') ? '完成'
                  : group.tools!.some(t => t.toolStatus === 'error') ? '失败'
                    : group.tools!.some(t => t.toolStatus === 'denied') ? '已拒绝'
                      : group.tools!.some(t => t.toolStatus === 'cancelled') ? '已取消'
                        : '运行中' }}
              </span>
              <PomeloIcon class="tool-expand-icon" :class="{ expanded: expandedTools.has(group.groupId!) }" name="chevron-down" :size="14" />
            </div>
            <!-- AI 发来的文件：不折叠，始终显示，手机点一下直接下载 -->
            <div v-if="group.tools!.some(t => deliveryFiles(t).length)" class="delivery-list">
              <template v-for="tool in group.tools" :key="'dl-' + tool.id">
                <div v-for="(f, fi) in deliveryFiles(tool)" :key="tool.id + '-' + fi" class="delivery-card">
                  <div class="delivery-card__icon">{{ fileIcon(f.ext || '') }}</div>
                  <div class="delivery-card__info">
                    <div class="delivery-card__name">{{ f.name }}</div>
                    <div class="delivery-card__meta">
                      {{ f.size }}<span v-if="f.note"> · {{ f.note }}</span>
                    </div>
                  </div>
                  <button
                    class="delivery-card__btn"
                    :disabled="downloadingUrl === f.url"
                    @click="downloadDelivered(f)"
                  >
                    <span v-if="downloadingUrl === f.url" class="delivery-spin"></span>
                    <template v-else>
                      <PomeloIcon name="download" :size="15" />
                      下载
                    </template>
                  </button>
                </div>
              </template>
            </div>
            <transition name="tool-expand">
              <div v-if="expandedTools.has(group.groupId!)" class="tool-group__list">
                <div v-for="tool in group.tools" :key="tool.id" class="tool-group__item" :class="{ running: tool.toolStatus === 'running' }">
                  <div class="tool-group__item-header">
                    <span class="tool-group__item-name" v-html="(TOOL_ICONS[tool.toolName || ''] || '') + '<span>' + escapeHtml(toolLabel(tool)) + '</span>'"></span>
                    <span class="tool-group__item-status">
                      <span v-if="tool.toolElapsed && tool.toolStatus !== 'running'" class="tool-elapsed">{{ tool.toolElapsed }}s</span>
                      <span class="message__tool-status" :class="tool.toolStatus">
                        {{ tool.toolStatus === 'success' ? '完成' : tool.toolStatus === 'error' ? '失败' : tool.toolStatus === 'denied' ? '已拒绝' : tool.toolStatus === 'cancelled' ? '已取消' : '执行中' }}
                      </span>
                    </span>
                  </div>
                  <!-- 文件路径卡片 + 下载按钮 -->
                  <div v-if="tool.toolFilePath && tool.toolStatus === 'success'" class="tool-file-row">
                    <div class="tool-file-card" @click="openFileLocation(tool.toolFilePath)">
                      <PomeloIcon name="file" :size="14" />
                      <span class="tool-file-card__path">{{ tool.toolFilePath }}</span>
                    </div>
                    <a class="tool-file-download" :href="fileDownloadUrl(tool.toolFilePath)" target="_blank" title="下载到手机">
                      <PomeloIcon name="download" :size="16" />
                    </a>
                  </div>
                  <pre v-if="tool.toolResult && !deliveryFiles(tool).length" class="message__tool-result" v-html="highlightToolResult(tool)"></pre>
                  <div v-if="tool.toolStatus === 'running'" class="tool-running-bar">
                    <div class="tool-running-bar__progress"></div>
                  </div>
                </div>
              </div>
            </transition>
          </div>
        </div>
      </template>
    </div>

    <!-- Toast 提示 -->
    <transition name="toast-fade">
      <div v-if="toastMessage" class="toast">{{ toastMessage }}</div>
    </transition>

    <!-- 回到底部浮动按钮 -->
    <transition name="scroll-fade">
      <button
        v-if="!userNearBottom && chatStore.messages.length > 0"
        class="scroll-bottom-btn"
        title="回到底部"
        @click="scrollToBottom(true)"
      >
        <PomeloIcon name="chevron-down" :size="18" />
      </button>
    </transition>

    <!-- 输入区 -->
    <footer ref="inputFooterRef" class="chat-input">
      <!-- 本会话"别再问"的规则要能看见、能撤销，不然权限就成了黑洞 -->
      <div v-if="sessionRules.length" class="session-rules">
        <span class="session-rules__text">本次会话已放行 {{ sessionRules.length }} 类操作</span>
        <button class="session-rules__btn" @click="revokeSessionRules">撤销</button>
      </div>

      <div class="composer">
        <!-- 待发送的图片 -->
        <div v-if="pendingImages.length" class="chat-input__thumbs">
          <div v-for="img in pendingImages" :key="img.id" class="thumb">
            <img :src="img.dataUrl" alt="待发送图片" @click="previewImage(img.dataUrl)" />
            <button class="thumb__remove" aria-label="移除" @click="removePendingImage(img.id)">
              <PomeloIcon name="x" :size="12" />
            </button>
          </div>
          <div v-if="imageBusy" class="thumb thumb--loading">
            <span class="thumb-spin"></span>
          </div>
        </div>

        <!-- 底部控制栏：权限模式在左、暂停/取消在右，统一同一排 -->
        <div class="composer-toolbar">
          <div class="permission-bar">
            <div class="safety-picker">
              <button
                class="safety-chip"
                :class="{ 'safety-chip--full': currentSafetyMode === 'relaxed' || tempAllowActive }"
                :aria-expanded="showSafetyMenu"
                :disabled="safetyBusy || settingsStore.safetyApplying"
                @click.stop="showSafetyMenu = !showSafetyMenu"
              >
                <span class="safety-chip__icon">{{ (currentSafetyMode === 'relaxed' || tempAllowActive) ? '✓' : '!' }}</span>
                <span>{{ currentSafetyLabel }}</span>
                <PomeloIcon name="chevron-down" :size="14" :class="{ open: showSafetyMenu }" />
              </button>
              <transition name="composer-panel">
                <div v-if="showSafetyMenu" class="safety-menu" role="menu">
                  <button
                    v-for="m in safetyModes"
                    :key="m.level"
                    class="safety-option"
                    :class="{ active: currentSafetyMode === m.level && !tempAllowActive }"
                    :disabled="safetyBusy || settingsStore.safetyApplying"
                    role="menuitemradio"
                    :aria-checked="currentSafetyMode === m.level && !tempAllowActive"
                    @click.stop="selectSafetyMode(m.level)"
                  >
                    <span class="safety-option__icon" :class="`safety-option__icon--${m.level}`">
                      {{ m.level === 'relaxed' ? '✓' : (m.level === 'strict' ? '!' : '◐') }}
                    </span>
                    <span class="safety-option__body">
                      <span class="safety-option__title">{{ m.title }}</span>
                      <span class="safety-option__desc">{{ m.desc }}</span>
                    </span>
                    <PomeloIcon
                      v-if="currentSafetyMode === m.level && !tempAllowActive"
                      name="check"
                      :size="18"
                      class="safety-option__check"
                    />
                  </button>

                  <div class="safety-menu__divider"></div>
                  <button
                    v-for="t in tempAllowOptions"
                    :key="t.scope"
                    class="safety-option safety-option--temp"
                    :class="{ active: tempAllowScope === t.scope }"
                    :disabled="safetyBusy || settingsStore.safetyApplying"
                    role="menuitemcheckbox"
                    :aria-checked="tempAllowScope === t.scope"
                    @click.stop="toggleTempAllow(t.scope)"
                  >
                    <span class="safety-option__icon safety-option__icon--temp">
                      {{ tempAllowScope === t.scope ? '✓' : t.icon }}
                    </span>
                    <span class="safety-option__body">
                      <span class="safety-option__title">{{ t.title }}</span>
                      <span class="safety-option__desc">{{ t.desc }}</span>
                    </span>
                    <PomeloIcon
                      v-if="tempAllowScope === t.scope"
                      name="check"
                      :size="18"
                      class="safety-option__check"
                    />
                  </button>
                </div>
              </transition>
            </div>

            <!-- 选择项目：放在权限胶囊右边（同豆包「选择项目 / 全部允许」一排），点开切换项目 -->
            <div class="project-picker">
              <button
                class="project-chip"
                :class="{ 'project-chip--open': showProjectSelector }"
                :aria-expanded="showProjectSelector"
                title="选择项目"
                @click.stop="showProjectSelector = !showProjectSelector"
              >
                <PomeloIcon name="folder" :size="14" />
                <span class="project-chip__label">{{ projectStore.currentProject?.name || '选择项目' }}</span>
                <PomeloIcon name="chevron-down" :size="14" :class="{ open: showProjectSelector }" />
              </button>
              <transition name="composer-panel">
                <div v-if="showProjectSelector" class="project-selector" @click.self="showProjectSelector = false">
                  <div class="project-selector__panel">
                    <div class="project-selector__header">切换项目</div>
                    <div class="project-selector__list">
                      <div
                        v-for="project in projectStore.projects"
                        :key="project.id"
                        class="project-selector__item"
                        :class="{ active: project.id === projectStore.currentProjectId }"
                        @click="handleSwitchProject(project.id)"
                      >
                        <div class="project-selector__item-icon">
                          <PomeloIcon name="folder" :size="18" />
                        </div>
                        <div class="project-selector__item-info">
                          <div class="project-selector__item-name">{{ project.name }}</div>
                          <div class="project-selector__item-path">{{ project.path }}</div>
                        </div>
                        <PomeloIcon v-if="project.id === projectStore.currentProjectId" name="check" :size="18" class="project-selector__check" />
                      </div>
                      <div v-if="!projectStore.projects.length" class="project-selector__empty">还没有项目，去「管理项目」添加一个</div>
                    </div>
                    <div class="project-selector__footer">
                      <button class="project-selector__add-btn" @click="goProjects">
                        <PomeloIcon name="plus" :size="16" />
                        管理项目
                      </button>
                    </div>
                  </div>
                </div>
              </transition>
            </div>
          </div>
          <!-- AI 回复中：暂停/继续 + 取消，与权限胶囊同一排 -->
          <div v-if="chatStore.isStreaming" class="composer-controls">
            <button class="control-chip" :class="{ active: isPaused }" @click="handlePauseResume">
              <PomeloIcon v-if="!isPaused" name="pause" :size="14" />
              <PomeloIcon v-else name="play" :size="14" />
              {{ isPaused ? '继续' : '暂停' }}
            </button>
            <button class="control-chip control-chip--cancel" @click="handleCancel">
              <PomeloIcon name="x" :size="14" />
              取消
            </button>
          </div>
        </div>

        <!-- 胶囊输入框：左相机 · 中间输入 · 右语音 + 展开 -->
        <div class="composer__pill" :class="{ 'is-open': composerExpanded }">
          <button
            class="pill-btn"
            title="相机 / 相册"
            :disabled="imageBusy || chatStore.isStreaming"
            @click="openImagePicker"
          >
            <PomeloIcon name="camera" :size="22" />
          </button>

          <textarea
            ref="textareaRef"
            v-model="chatStore.inputText"
            class="composer__input"
            :placeholder="composerPlaceholder"
            rows="1"
            @focus="onTextareaFocus"
            @input="autoResize"
            @keydown.enter.exact="handleEnterKey"
            @keydown.enter.ctrl="handleSend"
            @keydown.enter.meta="handleSend"
          ></textarea>

          <!-- 有文字 / 有图 / 回复中：发送或停止 -->
          <button
            v-if="canComposerSend"
            class="pill-send"
            :class="{ streaming: composerPrimaryAction === 'stop' }"
            :title="composerPrimaryAction === 'stop' ? '停止' : (composerPrimaryAction === 'answer' ? '发送回答' : '发送')"
            @click="composerPrimaryAction === 'stop' ? handleCancel() : handleSend()"
          >
            <PomeloIcon v-if="composerPrimaryAction !== 'stop'" name="send" :size="18" />
            <PomeloIcon v-else name="stop" :size="18" />
          </button>
          <template v-else>
            <!-- 输入框为空：语音（按住说话）。浏览器不支持语音识别时不放这个按钮，免得点了只能提示不支持 -->
            <button
              v-if="voiceSupported"
              class="pill-btn voice-btn"
              :class="{ active: isListening }"
              title="按住说话"
              @mousedown.prevent="startVoicePress"
              @touchstart.prevent="startVoicePress"
              @mouseup.prevent="endVoicePress"
              @touchend.prevent="endVoicePress"
              @mouseleave="cancelVoicePress"
              @touchmove="handleVoiceMove"
            >
              <PomeloIcon name="voice" :size="22" />
            </button>
            <!-- "+" 展开面板：相机 / 相册 / 项目 + 深度思考 / 联网搜索 -->
            <button
              class="pill-btn pill-btn--more"
              :class="{ active: composerExpanded, 'has-dot': deepThinking || webSearch }"
              :aria-expanded="composerExpanded"
              :title="composerExpanded ? '收起' : '更多'"
              @click="toggleComposer"
            >
              <PomeloIcon :name="composerExpanded ? 'x' : 'plus'" :size="22" />
            </button>
          </template>
        </div>

        <!-- 展开面板 -->
        <transition name="composer-panel">
          <div v-if="composerExpanded" class="composer-panel">
            <div class="composer-tiles">
              <button class="composer-tile" @click="pickFromCamera">
                <PomeloIcon name="camera" :size="24" />
                <span>相机</span>
              </button>
              <button class="composer-tile" @click="pickFromAlbum">
                <PomeloIcon name="image" :size="24" />
                <span>相册</span>
              </button>
              <button class="composer-tile" @click="openProjectFromComposer">
                <PomeloIcon name="folder" :size="24" />
                <span>项目</span>
                <span class="composer-tile__meta">{{ projectStore.currentProject?.name || '未选择' }}</span>
              </button>
            </div>
            <div class="composer-toggles">
              <button
                class="composer-toggle"
                :class="{ on: deepThinking }"
                @click="deepThinking = !deepThinking"
              >
                <span class="composer-toggle__label">深度思考</span>
                <span class="composer-toggle__switch"></span>
              </button>
              <button
                class="composer-toggle"
                :class="{ on: webSearch }"
                @click="webSearch = !webSearch"
              >
                <span class="composer-toggle__label">联网搜索</span>
                <span class="composer-toggle__switch"></span>
              </button>
            </div>
          </div>
        </transition>

        <input
          ref="imageInput"
          type="file"
          accept="image/*"
          multiple
          class="hidden-file-input"
          @change="onImagePicked"
        />
        <!-- 相机：capture 让手机直接开相机拍照；桌面浏览器会忽略它，退化成选图片 -->
        <input
          ref="cameraInput"
          type="file"
          accept="image/*"
          capture="environment"
          class="hidden-file-input"
          @change="onImagePicked"
        />
      </div>

      <div class="composer-note">内容由 AI 生成，注意核实</div>
    </footer>

    <!-- 顶部/底部渐隐模糊过渡：消息滚到顶栏/底栏边缘时柔和虚化消失，不再是生硬的横切 -->
    <div class="chat-fade chat-fade--top" aria-hidden="true"></div>
    <div class="chat-fade chat-fade--bottom" aria-hidden="true"></div>

    <!-- 图片预览 -->
    <div v-if="previewSrc" class="image-preview" @click="previewSrc = ''">
      <img :src="previewSrc" alt="预览" />
      <button class="image-preview__close" aria-label="关闭" @click.stop="previewSrc = ''">
        <PomeloIcon name="x" :size="18" />
      </button>
    </div>

    <!-- 全屏语音输入界面 -->
    <div
      v-if="showVoiceOverlay" class="voice-overlay"
      @touchmove.prevent="handleVoiceMove"
      @mousemove.prevent="handleVoiceMouseMove"
      @mouseup.prevent="endVoicePress"
      @touchend.prevent="endVoicePress"
    >
      <div class="voice-overlay__content">
        <div class="voice-overlay__icon" :class="{ cancel: voiceCancelMode }">
          <PomeloIcon v-if="!voiceCancelMode" name="mic" :size="48" />
          <PomeloIcon v-else name="x" :size="48" />
        </div>
        <div class="voice-overlay__text">
          {{ voiceCancelMode ? '松开手指，取消发送' : '松手发送，上滑取消' }}
        </div>
        <div class="voice-overlay__wave">
          <span v-for="i in 30" :key="i" class="wave-bar" :style="{ animationDelay: (i * 0.05) + 's', height: (20 + Math.random() * 30) + 'px' }"></span>
        </div>
        <div v-if="chatStore.inputText" class="voice-overlay__result">
          {{ chatStore.inputText }}
        </div>
      </div>
    </div>

    <!-- 复制成功 toast -->
    <Transition name="toast">
      <div v-if="copyToast" class="copy-toast">
        <PomeloIcon name="check" :size="16" />
        {{ copyToast }}
      </div>
    </Transition>

    <!-- 运行详情：这次任务到底调了什么工具、慢在哪 -->
    <Teleport to="body">
      <Transition name="sheet">
        <div v-if="traceOpen" class="trace-overlay" @click.self="traceOpen = false">
          <div class="trace-sheet">
            <div class="trace-sheet__bar"></div>
            <div class="trace-sheet__head">
              <h3>运行详情</h3>
              <div class="trace-head__actions">
                <button class="trace-copy" :disabled="!currentChatId" @click="copyDiagnostics">复制诊断</button>
                <button class="trace-close" @click="traceOpen = false">×</button>
              </div>
            </div>
            <div v-if="traceLoading" class="trace-empty">加载中…</div>
            <template v-else-if="traceData">
              <div class="trace-stats">
                <div><b>{{ traceData.summary.tool_calls ?? 0 }}</b><span>工具调用</span></div>
                <div><b>{{ traceData.summary.tool_time ?? 0 }}s</b><span>工具耗时</span></div>
                <div><b>{{ traceData.summary.failed ?? 0 }}</b><span>失败</span></div>
                <div><b>{{ traceData.summary.wall_time ?? 0 }}s</b><span>总耗时</span></div>
              </div>

              <div v-if="traceRoute" class="trace-card trace-route">
                <div class="trace-card__title">模型路由</div>
                <div class="trace-route__main">
                  <span class="trace-route__mode">{{ traceRoute.mode_label }}</span>
                  {{ traceRoute.primary_label }}
                </div>
                <div class="trace-route__sub">{{ traceRoute.reason }}</div>
                <div v-if="traceRoute.fallbacks_label" class="trace-route__sub">降级顺序：{{ traceRoute.fallbacks_label }}</div>
                <div class="trace-route__sub">
                  本任务模型调用 {{ traceData.summary.model_calls ?? 0 }} 次 · 模型耗时 {{ traceData.summary.model_time ?? 0 }}s
                  <template v-if="(traceData.summary.total_tokens ?? 0) > 0">
                    · 约 {{ traceData.summary.total_tokens }} tokens（输入 {{ traceData.summary.prompt_tokens ?? 0 }} / 输出 {{ traceData.summary.completion_tokens ?? 0 }}）
                  </template>
                  <template v-if="(traceData.summary.model_failed ?? 0) > 0 || (traceData.summary.model_fallbacks ?? 0) > 0">
                    · 失败 {{ traceData.summary.model_failed ?? 0 }} 次 · 降级 {{ traceData.summary.model_fallbacks ?? 0 }} 次
                  </template>
                </div>
              </div>

              <div v-if="traceModelEntries.length" class="trace-card">
                <div class="trace-card__title">模型调用</div>
                <div v-for="(m, i) in traceModelEntries" :key="`m-${i}`" class="trace-item" :class="{ fail: m.ok === false }">
                  <span class="trace-item__t">{{ m.ts }}s</span>
                  <span class="trace-item__name">第{{ m.round || i + 1 }}轮</span>
                  <span class="trace-item__arg">{{ m.provider }}/{{ m.model }}<template v-if="m.fallback"> · 已降级</template></span>
                  <span class="trace-item__cost">{{ m.elapsed }}s<template v-if="m.total_tokens"> · {{ m.total_tokens }} tok</template></span>
                </div>
              </div>

              <div class="trace-card">
                <div class="trace-card__title">工具调用</div>
                <div v-if="!traceToolEntries.length" class="trace-empty trace-empty--inline">这次任务没有工具调用记录</div>
                <div v-else class="trace-list">
                  <div v-for="(e, i) in traceToolEntries" :key="i" class="trace-item" :class="{ fail: e.ok === false }">
                    <span class="trace-item__t">{{ e.ts }}s</span>
                    <span class="trace-item__name">{{ e.tool }}</span>
                    <span class="trace-item__arg">{{ traceArg(e) }}</span>
                    <span class="trace-item__cost">{{ e.elapsed }}s<template v-if="e.cached"> ·缓存</template></span>
                  </div>
                </div>
              </div>

              <div v-if="rollbackInfo && (rollbackInfo.available || rollbackInfo.rolled_back_at)" class="trace-card trace-rollback">
                <div class="trace-card__title">任务级文件回滚</div>
                <template v-if="rollbackInfo.available">
                  <div class="trace-rollback__note">
                    本任务改过 {{ rollbackInfo.count }} 个文件（修改 {{ rollbackInfo.modified }} · 新建 {{ rollbackInfo.created }}<template v-if="rollbackInfo.by_shell"> · 其中 Shell 直接改盘 {{ rollbackInfo.by_shell }}</template><template v-if="rollbackInfo.skipped"> · 无法备份 {{ rollbackInfo.skipped }}</template>）。回滚会恢复修改前内容并删除新建文件；已追踪文件工具与 Shell 在项目目录内的改动（跳过依赖/构建目录，单文件 ≤2MB、总备份 ≤100MB、最多 5000 个文件）。
                  </div>
                  <button class="trace-ckpt__btn trace-rollback__btn" @click="rollbackTaskFiles">回滚本任务改动</button>
                </template>
                <div v-else class="trace-rollback__note">本任务的文件改动已回滚（{{ rollbackInfo.rolled_back_at }}）。</div>
              </div>

              <div v-if="checkpoints.length" class="trace-ckpts">
                <div class="trace-ckpts__title">单文件旧版本备份（点“恢复”可退回）</div>
                <div v-for="c in checkpoints" :key="c.name" class="trace-ckpt">
                  <span class="trace-ckpt__name">{{ c.name.split('_').slice(1).join('_') }}</span>
                  <span class="trace-ckpt__size">{{ (c.size / 1024).toFixed(1) }}KB</span>
                  <button class="trace-ckpt__btn" @click="restoreCheckpoint(c)">恢复</button>
                </div>
              </div>
            </template>
            <div v-else class="trace-empty">暂时读不到运行记录</div>
          </div>
        </div>
      </Transition>
    </Teleport>

    <!-- ask_user 选择弹窗：和危险操作确认一样是模态框，点遮罩不关闭 -->
    <div
      v-if="activePendingQuestion"
      class="confirm-overlay question-overlay"
      role="dialog"
      aria-modal="true"
      :aria-label="activePendingQuestion.question || '请选择'"
    >
      <div class="confirm-dialog question-dialog">
        <QuestionCard
          :key="activePendingQuestion.requestId"
          :question="activePendingQuestion"
          @answer="answerActiveQuestion"
        />
      </div>
    </div>

    <!-- 危险操作确认对话框；点遮罩不再算"取消"——手机上手一滑就误拒，必须显式点按钮 -->
    <div v-if="showConfirmDialog" class="confirm-overlay">
      <div class="confirm-dialog">
        <div class="confirm-icon">⚠️</div>
        <h3 class="confirm-title">需要确认操作</h3>
        <p class="confirm-description">{{ confirmData.description }}</p>
        <p v-if="confirmRuleLabel" class="confirm-rule">选「本次都允许」= 本次对话不再询问：{{ confirmRuleLabel }}</p>
        <div class="confirm-actions">
          <button class="confirm-btn cancel" @click="handleConfirmAction(false)">拒绝</button>
          <button class="confirm-btn session" @click="handleConfirmAction(true, true)">本次都允许</button>
          <button class="confirm-btn confirm" @click="handleConfirmAction(true)">允许</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { errorMessage, errorName } from '@/utils/error'
import type { DeliveredFile, RuntimeSnapshot, TraceData, TraceEntry, RouteInfo, RollbackInfo, CheckpointItem, QuestionInput, ConfirmInput } from '@/types/api'
import type { WsInboundMessage } from '@/types/chat'
import type { SpeechRecognitionInstance, SpeechRecognitionEventLike } from '@/types/window'
import { KB_EVENT } from '../utils/viewport'
import { useRouter } from 'vue-router'
import { useChatStore } from '@/stores/chat'
import type { ChatMessage, TaskStatus } from '@/stores/chat'
import { planChunk } from '@/utils/streamChunks'
import { useSettingsStore } from '@/stores/settings'
import { useProjectStore } from '@/stores/project'
import ChatHistoryDrawer from '@/components/ChatHistoryDrawer.vue'
import PomeloIcon from '@/components/PomeloIcon.vue'
import ChangeSummaryCard from '@/components/ChangeSummaryCard.vue'
import QuestionCard from '@/components/QuestionCard.vue'
import type { QuestionPayload } from '@/types/question'
import { convertTaskMessages } from '@/utils/taskMessages'
import { useChatProjectSync } from '@/composables/useChatProjectSync'
import { groupMessages } from '@/composables/useMessageGroups'
import { renderMarkdown, renderMermaid, renderECharts, escapeHtml } from '@/utils/markdown'
import { copyText, confirmDialog } from '@/utils/dialog'
import { resolveEditSummary, stripChangeRecordText } from '@/utils/changeRecord'

function editSummaryOf(msg: ChatMessage) {
  return resolveEditSummary(msg)
}

// markdown 渲染缓存：以「消息 id + 内容 + 是否在流式」为键做记忆化。
// 一版内容只渲染一次，内容一变立刻重渲染——之前把渲染结果挂在消息对象上（msg.__html），
// 会被 deep watch 一起写进 localStorage：每条回答等于存两份，长对话很快顶满 5MB，
// 触发"截断旧消息"，用户看到的就是历史无缘无故少了。
const htmlCache = new Map<string, string>()
function debouncedRender(msg: ChatMessage): string {
  const streaming = msg.status === 'streaming'
  const key = `${msg.id}|${streaming ? 1 : 0}|${msg.content}`
  const cached = htmlCache.get(key)
  if (cached !== undefined) return cached
  // 旧版回答正文末尾拼的「（本次改动记录：…）」不再当正文渲染，改由状态框展示
  const html = renderMarkdown(stripChangeRecordText(msg.content), streaming)
  htmlCache.set(key, html)
  // 控制缓存大小（长对话里每条内容都会留一份，别无限长）
  if (htmlCache.size > 300) {
    const firstKey = htmlCache.keys().next().value
    if (firstKey) htmlCache.delete(firstKey)
  }
  return html
}
import 'highlight.js/styles/github-dark.css'

const router = useRouter()
const chatStore = useChatStore()
const settingsStore = useSettingsStore()
const projectStore = useProjectStore()
// 全局历史跨项目共享：项目同步逻辑独立成 composable，避免 ChatView 继续膨胀
const {
  activeChatProjectPath,
  syncProjectForChat,
  syncRestoredChatProject,
  clearActiveChatProject,
} = useChatProjectSync()
const showProjectSelector = ref(false)
// 顶部标题 = 当前对话的历史标题（不是项目名）。新对话还没有标题时显示「新对话」
const currentChatTitle = ref('')
const headerTitle = computed(() => (chatStore.currentChatId && currentChatTitle.value.trim())
  ? currentChatTitle.value.trim()
  : '新对话')
/** 从后端任务列表里补当前对话标题（刷新页面恢复对话、切换对话后兜底用） */
async function refreshCurrentChatTitle(chatId: string = currentChatId.value) {
  if (!chatId) return
  try {
    const r = await settingsStore.apiFetch('/tasks')
    if (!r.ok) return
    const data = await r.json()
    const task = (data.tasks || []).find((t: { id?: string }) => t?.id === chatId)
    const title = typeof task?.title === 'string' ? task.title.trim() : ''
    if (title && chatStore.currentChatId === chatId) currentChatTitle.value = title
  } catch {
    /* 拿不到标题不影响聊天，保持现状 */
  }
}
/** 抽屉里重命名了当前对话：顶部标题同步改掉 */
function handleChatRenamed(payload: { id: string; title: string }) {
  if (payload && payload.id && payload.id === chatStore.currentChatId && payload.title) {
    currentChatTitle.value = payload.title
  }
}
// "+" 展开面板（相机 / 相册 / 项目 + 模式开关）
const composerExpanded = ref(false)
const showSafetyMenu = ref(false)
const safetyBusy = ref(false)
type TempAllowScope = 'all' | 'file_ops' | 'shell'
const tempAllowScope = ref<'' | TempAllowScope>('')
const tempAllowActive = computed(() => !!tempAllowScope.value)
const tempAllowOptions: Array<{ scope: TempAllowScope; title: string; desc: string; icon: string }> = [
  { scope: 'file_ops', title: '本对话仅允许改文件', desc: '只放行项目内的文件修改；项目外修改和命令仍会询问', icon: '✎' },
  { scope: 'shell', title: '本对话仅允许普通命令', desc: '只放行普通 Shell 命令；危险或越出项目的命令仍会询问', icon: '›' },
  { scope: 'all', title: '本次对话全部允许', desc: '只对当前对话生效，不改全局设置；重启或删除对话后失效', icon: '↻' },
]
const TEMP_SCOPE_LABELS: Record<TempAllowScope, string> = {
  all: '本次对话全部允许',
  file_ops: '本对话仅允许改文件',
  shell: '本对话仅允许普通命令',
}
type SafetyMode = 'strict' | 'normal' | 'relaxed'
const safetyModes: Array<{ level: SafetyMode; title: string; desc: string }> = [
  { level: 'strict', title: '始终询问', desc: '在本地电脑上改文件或执行命令始终询问' },
  { level: 'normal', title: '按需确认', desc: '只针对有风险的操作进行询问' },
  { level: 'relaxed', title: '全部允许', desc: '不受限制地改文件、执行命令和运行工具' },
]
/** 以真实开关判断当前档位：旧配置可能 level=normal 但文件/命令开关都关着，实际等同始终询问 */
const currentSafetyMode = computed<SafetyMode>(() => {
  if (settingsStore.safetyLevel === 'relaxed') return 'relaxed'
  if (
    settingsStore.safetyLevel === 'strict' ||
    (!settingsStore.autoApproveFileOps && !settingsStore.autoApproveShell)
  ) return 'strict'
  return 'normal'
})
const currentSafetyLabel = computed(
  () => tempAllowScope.value
    ? TEMP_SCOPE_LABELS[tempAllowScope.value]
    : (safetyModes.find(m => m.level === currentSafetyMode.value)?.title || '按需确认')
)
async function setTempAllow(enabled: boolean, scope: TempAllowScope = 'all'): Promise<boolean> {
  if (!currentChatId.value) throw new Error('请先打开或新建一个对话')
  const r = await settingsStore.apiFetch('/approvals/temp-allow', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_id: currentChatId.value, enabled, scope }),
  })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(String((d as { detail?: string })?.detail || '操作失败，请重试'))
  if (!d.enabled) {
    tempAllowScope.value = ''
  } else {
    const returned = d.scope as TempAllowScope
    tempAllowScope.value = returned && TEMP_SCOPE_LABELS[returned] ? returned : scope
  }
  return tempAllowActive.value
}
async function toggleTempAllow(scope: TempAllowScope) {
  if (safetyBusy.value || settingsStore.safetyApplying) return
  if (!currentChatId.value) {
    showSafetyMenu.value = false
    showToast('先打开或新建一个对话，再开启本次对话放行')
    return
  }
  // 再点一次已勾选的项 = 关闭本次对话放行
  const next = tempAllowScope.value !== scope
  if (next) {
    const confirmText = scope === 'all'
      ? '开启后，当前对话里的文件修改、Shell 命令、代码编排和自定义工具都直接放行，不再逐次确认。\n\n极端危险命令（格式化磁盘、批量删除系统目录、关机等）仍会最后确认。只对当前对话生效，不改全局档位；后端重启或删除对话后自动失效。'
      : scope === 'file_ops'
        ? '开启后，当前对话里针对项目内文件的写入/编辑不再逐次确认。\n\n项目外文件、删除类命令和 Shell 命令仍会询问；极端危险命令始终最后确认。只对当前对话生效。'
        : '开启后，当前对话里的普通 Shell 命令（非危险、不越出项目）不再逐次确认。\n\n危险命令、敏感操作和文件修改仍会询问；极端危险命令始终最后确认。只对当前对话生效。'
    const ok = await confirmDialog(confirmText, `开启「${TEMP_SCOPE_LABELS[scope]}」？`)
    if (!ok) return
  }
  safetyBusy.value = true
  try {
    const enabled = await setTempAllow(next, scope)
    showSafetyMenu.value = false
    showToast(
      enabled
        ? `已开启「${TEMP_SCOPE_LABELS[scope]}」，只对当前对话生效`
        : '已关闭本次对话放行，恢复原档位'
    )
  } catch (e) {
    showToast(errorMessage(e) || '操作失败，请确认后端已连接')
  } finally {
    safetyBusy.value = false
  }
}
async function selectSafetyMode(level: SafetyMode) {
  if (safetyBusy.value || settingsStore.safetyApplying) return
  if (level === currentSafetyMode.value && !tempAllowActive.value) {
    showSafetyMenu.value = false
    return
  }
  if (level === 'relaxed' && currentSafetyMode.value !== 'relaxed') {
    const ok = await confirmDialog(
      '开启「全部允许」后，AI 不再逐次向你确认：可直接修改电脑上任意位置的文件、执行 Shell 命令（含删除类命令）、运行代码编排和自定义工具。\n\n极端危险命令（格式化磁盘、批量删除系统目录、关机等）仍会最后确认。请只在完全信任当前任务时开启。',
      '开启全部允许？'
    )
    if (!ok) return
  }
  safetyBusy.value = true
  try {
    await settingsStore.applySafetyPreset(level)
    // 选永久档位时同时关闭「本次对话」临时放行，避免界面显示和实际权限打架
    if (tempAllowActive.value) {
      try { await setTempAllow(false) } catch { /* 不影响已生效的全局档位 */ }
    }
    showSafetyMenu.value = false
    showToast(
      level === 'relaxed'
        ? '已开启「全部允许」，之后不再逐次确认'
        : `已切换为「${safetyModes.find(m => m.level === level)?.title}」`
    )
  } catch (e) {
    showToast(errorMessage(e) || '切换失败，请确认后端已连接')
  } finally {
    safetyBusy.value = false
  }
}
const showHeaderMenu = ref(false)
const messagesContainer = ref<HTMLElement | null>(null)

// 消息分组 - 把连续的工具调用合并成一个组
const hasEarlierMessages = computed(() => {
  if (!currentChatId.value) return false
  return chatStore.hasMoreHistory
})
const currentModel = computed(() => {
  const p = settingsStore.providers.find((p) => p.enabled)
  return p ? p.model : '未配置'
})

const groupedMessages = computed(() => groupMessages(chatStore.messages))

// 工具调用折叠状态
const expandedTools = ref<Set<string>>(new Set())

function toggleTool(msgId: string) {
  if (expandedTools.value.has(msgId)) {
    expandedTools.value.delete(msgId)
  } else {
    expandedTools.value.add(msgId)
  }
}

const TOOL_ICONS: Record<string, string> = {
  read_file: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>',
  write_file: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>',
  edit_file: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>',
  list_dir: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>',
  run_shell: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>',
  search_files: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
  glob_files: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
  find_symbol: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>',
  web_search: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>',
  get_weather: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19a4.5 4.5 0 1 0 0-9h-1.8A7 7 0 1 0 4 15.9"/></svg>',
  git_status: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3"/><circle cx="6" cy="6" r="3"/><path d="M6 21V9a9 9 0 0 0 9 9"/></svg>',
  git_diff: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M16 3h5v5"/><path d="M8 21H3v-5"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/></svg>',
  final_answer: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>',
  save_note: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>',
}

const TOOL_NAMES: Record<string, string> = {
  read_file: '查看文件',
  write_file: '写入文件',
  edit_file: '编辑文件',
  list_dir: '浏览目录',
  run_shell: '执行命令',
  search_files: '搜索文件',
  glob_files: '匹配文件',
  find_symbol: '查找符号',
  web_search: '搜索网络',
  get_weather: '查询天气',
  git_status: '查看Git状态',
  git_diff: '查看Git差异',
  send_file_to_user: '发送文件',
  final_answer: '完成回答',
  save_note: '记录笔记',
}

function toolLabel(tool: ChatMessage): string {
  const name = tool.toolName || ''
  return TOOL_NAMES[name] || name
}

// 空状态快捷建议
function sendSuggestion(text: string) {
  chatStore.inputText = text
  handleSend()
}

// Toast 提示
const toastMessage = ref('')
let toastTimer: ReturnType<typeof setTimeout> | null = null
function showToast(msg: string) {
  toastMessage.value = msg
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => toastMessage.value = '', 2000)
}

async function openFileLocation(filePath: string) {
  try {
    // 必须走 apiFetch 带 token，裸 fetch 会 401，用户看到的是"点了没反应"
    const r = await settingsStore.apiFetch('/open-file', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: filePath })
    })
    if (!r.ok) showToast(r.status === 401 ? '还没和电脑配对' : '打开失败')
  } catch (e) {
    console.error('打开文件位置失败', e)
    showToast('打开失败')
  }
}

// 工具输出语法高亮（只引常用语言，别把 190 种语言全打包）
import hljs from 'highlight.js/lib/common'
function highlightToolResult(tool: ChatMessage): string {
  const result = tool.toolResult || ''
  if (!result) return ''
  const toolName = tool.toolName || ''
  let lang = 'plaintext'
  if (toolName === 'run_shell') lang = 'shell'
  else if (toolName === 'read_file') {
    const path = tool.toolFilePath || (typeof tool.toolArgs?.path === 'string' ? tool.toolArgs.path : '')
    if (path.endsWith('.py')) lang = 'python'
    else if (path.endsWith('.js') || path.endsWith('.ts')) lang = 'javascript'
    else if (path.endsWith('.json')) lang = 'json'
    else if (path.endsWith('.md')) lang = 'markdown'
  }
  try {
    return hljs.highlight(result, { language: lang }).value
  } catch {
    return escapeHtml(result)
  }
}

const GROUP_ICON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/></svg>'
function toolSummaryHtml(tools: ChatMessage[]): string {
  const running = tools.find(t => t.toolStatus === 'running')
  const t = running || tools[0]
  const icon = tools.length > 1 ? GROUP_ICON : (TOOL_ICONS[t.toolName || ''] || '')
  const name = escapeHtml(toolLabel(t))
  const elapsed = t.toolElapsed ? ` (${t.toolElapsed}s)` : ''
  const pulse = running ? '<span class="tool-pulse-dot"></span>' : ''
  const label = tools.length > 1 ? `${tools.length} 个操作` : name + elapsed
  return pulse + icon + '<span>' + label + '</span>'
}

// ===== AI 发文件给用户 =====
// 工具 send_file_to_user 的返回值是一段 JSON：
// {"type":"file_delivery","files":[{name,size,url,note,ext}],...}
// 这里解析出来渲染成下载卡片，原始 JSON 不再当文本展示。
const deliveryCache = new Map<string, DeliveredFile[]>()
function deliveryFiles(tool: ChatMessage): DeliveredFile[] {
  if (!tool) return []
  if (tool.toolName !== 'send_file_to_user') return []
  const raw = tool.toolResult
  if (!raw || typeof raw !== 'string') return []
  const cacheKey = tool.id || raw
  const cached = deliveryCache.get(cacheKey)
  if (cached) return cached
  let files: DeliveredFile[] = []
  try {
    const data = JSON.parse(raw)
    if (data && data.type === 'file_delivery' && Array.isArray(data.files)) {
      files = data.files.filter((f: DeliveredFile) => f && typeof f.url === 'string')
    }
  } catch {
    files = []
  }
  deliveryCache.set(cacheKey, files)
  return files
}

const downloadingUrl = ref('')
async function downloadDelivered(file: DeliveredFile) {
  if (!file?.url || downloadingUrl.value) return
  downloadingUrl.value = file.url
  try {
    const r = await settingsStore.apiFetch(file.url)
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    const blob = await r.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = file.name || 'download'
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 30000)
    showToast(`开始下载 ${file.name}`)
  } catch (e) {
    // 兜底：直接用后端地址打开（手机浏览器会走它自己的下载/分享）
    try {
      const abs = `${settingsStore.backendUrl || ''}${file.url}`
      window.open(abs, '_blank')
    } catch {
      showToast(`下载失败：${errorMessage(e) || e}`)
    }
  } finally {
    downloadingUrl.value = ''
  }
}

function fileDownloadUrl(path: string): string {
  if (!path) return '#'
  const base = (settingsStore.backendUrl || '').replace(/\/$/, '')
  // 用 at=：下载接口的 token= 是投递令牌，撞名会让链接 404
  const token = settingsStore.apiToken ? `&at=${encodeURIComponent(settingsStore.apiToken)}` : ''
  return `${base}/api/files/download?path=${encodeURIComponent(path)}${token}`
}

function fileIcon(ext: string): string {
  const code = ['py', 'ts', 'tsx', 'js', 'vue', 'rs', 'go', 'java', 'c', 'cpp', 'json', 'html', 'css']
  const doc = ['md', 'txt', 'pdf', 'docx', 'doc']
  const img = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg']
  if (img.includes(ext)) return '🖼'
  if (code.includes(ext)) return '📄'
  if (doc.includes(ext)) return '📝'
  return '📦'
}

// 模式开关
const deepThinking = ref(false)
const webSearch = ref(false)

// 任务控制状态
const isPaused = ref(false)

// 语音输入 - 按住说话，松手发送，上滑取消
// 语音识别需要安全上下文（https 或 localhost）。
// 手机通过 http://192.168.x.x 打开时 API 虽然存在，但一调用必然 not-allowed，
// 所以这里连"能力"一起判断，别给用户一个点了没反应的按钮。
const voiceSupported = ref(
  typeof window !== 'undefined'
  && window.isSecureContext
  && ('webkitSpeechRecognition' in window || 'SpeechRecognition' in window)
)
const isListening = ref(false)
const showVoiceOverlay = ref(false)
const voiceCancelMode = ref(false)
let recognition: SpeechRecognitionInstance | null = null
let voiceStartY = 0
const voiceCancelThreshold = 80 // 上滑超过80px取消

function startVoicePress(event: MouseEvent | TouchEvent) {
  if (!voiceSupported.value) return
  event.preventDefault()

  // 获取起始Y坐标
  if ('touches' in event) {
    voiceStartY = event.touches[0].clientY
  } else {
    voiceStartY = event.clientY
  }

  voiceCancelMode.value = false
  showVoiceOverlay.value = true
  startVoiceInput()
}

function endVoicePress(event: MouseEvent | TouchEvent) {
  if (!isListening.value && !showVoiceOverlay.value) return
  event.preventDefault()

  const wasCancelMode = voiceCancelMode.value

  stopVoiceInput()
  showVoiceOverlay.value = false
  voiceCancelMode.value = false

  if (wasCancelMode) {
    // 取消模式：清空输入
    chatStore.inputText = ''
  } else if (chatStore.inputText.trim()) {
    // 发送模式：发送识别的文字
    handleSend()
  }
}

function cancelVoicePress() {
  if (!showVoiceOverlay.value) return
  stopVoiceInput()
  showVoiceOverlay.value = false
  voiceCancelMode.value = false
  chatStore.inputText = ''
}

function handleVoiceMove(event: TouchEvent) {
  if (!showVoiceOverlay.value) return
  const currentY = event.touches[0].clientY
  const diff = voiceStartY - currentY // 上滑为正

  voiceCancelMode.value = diff > voiceCancelThreshold
}

function handleVoiceMouseMove(event: MouseEvent) {
  if (!showVoiceOverlay.value) return
  const diff = voiceStartY - event.clientY // 上滑为正

  voiceCancelMode.value = diff > voiceCancelThreshold
}

function startVoiceInput() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition
  if (!SpeechRecognition) return

  // 清空之前的输入
  chatStore.inputText = ''

  recognition = new SpeechRecognition()
  recognition.lang = 'zh-CN'
  recognition.continuous = true
  recognition.interimResults = true

  recognition.onresult = (event: SpeechRecognitionEventLike) => {
    let transcript = ''
    for (let i = event.resultIndex; i < event.results.length; i++) {
      transcript += event.results[i][0].transcript
    }
    chatStore.inputText = transcript
  }

  recognition.onerror = (event: { error?: string }) => {
    console.error('语音识别错误:', event.error)
    isListening.value = false
  }

  recognition.onend = () => {
    isListening.value = false
  }

  try {
    recognition.start()
    isListening.value = true
  } catch (e) {
    console.error('语音识别启动失败:', e)
  }
}

function stopVoiceInput() {
  if (recognition) {
    try {
      recognition.stop()
    } catch {
      // ignore
    }
    recognition = null
  }
  isListening.value = false
}

// 危险操作确认对话框
type ConfirmPayload = {
  requestId: string
  toolName: string
  description: string
  toolArgs: Record<string, unknown>
  ruleLabel?: string
  /** 这个审批属于哪个对话：多任务并发时不能弹错窗口 */
  taskId?: string
}
const showConfirmDialog = ref(false)
const confirmData = ref<ConfirmPayload>({
  requestId: '',
  toolName: '',
  description: '',
  toolArgs: {},
})
// 每个对话挂着的审批（切回该对话时再弹出来）
const pendingConfirmsByTask: Record<string, ConfirmPayload> = {}
// 每个对话挂着的选项卡片（ask_user）：切回该对话/断线重连时恢复
// 用 reactive 让底部输入框和发送按钮能即时感知「正在等选择」
const pendingQuestionByTask = reactive<Record<string, QuestionPayload>>({})

function toQuestionPayload(data: QuestionInput, fallbackTaskId = ''): QuestionPayload {
  const rawOptions = Array.isArray(data?.options) ? data.options : []
  const options = rawOptions
    .map((o) => {
      if (typeof o === 'string') return { label: o.trim() }
      const label = String(typeof o === 'object' ? (o.label || o.text || o.value || '') : o).trim()
      const desc = String(o?.description || '').trim()
      return { label, ...(desc ? { description: desc } : {}) }
    })
    .filter((o: { label: string }) => o.label)
  const multi = data?.multi_select ?? data?.multiSelect
  const allow = data?.allow_custom ?? data?.allowCustom
  const selected = Array.isArray(data?.selected)
    ? data.selected.map((s) => String(s)).filter(Boolean)
    : undefined
  return {
    requestId: String(data?.request_id || data?.requestId || ''),
    taskId: String(data?.task_id || fallbackTaskId || ''),
    header: String(data?.header || ''),
    question: String(data?.question || ''),
    options,
    multiSelect: multi === true,
    allowCustom: allow !== false,
    answered: data?.answered === true,
    ...(selected ? { selected } : {}),
    custom: typeof data?.custom === 'string' ? data.custom : undefined,
    skipped: data?.skipped === true,
    expired: data?.expired === true,
  }
}

function questionRecordLabel(q: QuestionPayload): string {
  if (q.skipped) return '已跳过，由 AI 自己决定'
  const picked = (q.selected || []).map(s => String(s).trim()).filter(Boolean)
  const custom = String(q.custom || '').trim()
  if (picked.length && custom) return `已选择：${picked.join('、')}；自定义：${custom}`
  if (picked.length) return `已选择：${picked.join('、')}`
  if (custom) return `自定义回答：${custom}`
  if (q.expired) return '没有回答，已失效'
  if (q.answered) return '已回答'
  return q.question || '等待选择'
}

/** ask_user 用模态弹窗展示，不再往聊天记录里插可交互卡片；这里只把流式旁白收尾 */
function ensureQuestionCard(q: QuestionPayload, chatId = currentChatId.value) {
  if (!chatId || currentChatId.value !== chatId || !q.requestId) return
  for (const m of [...chatStore.messages]) {
    if (m.role === 'assistant' && m.status === 'streaming') {
      if (!m.content && !m.thinking) chatStore.removeMessage(m.id)
      else chatStore.updateMessage(m.id, { status: 'done' })
    }
  }
}

/** 作答/失效后在当前聊天里留一条轻量结果记录；同 requestId 只留一条 */
function recordQuestionResult(q: QuestionPayload, patch: Partial<QuestionPayload>, chatId = currentChatId.value) {
  if (!q.requestId || !chatId || currentChatId.value !== chatId) return
  const existing = chatStore.messages.find(
    m => m.role === 'question' && m.question?.requestId === q.requestId
  )
  if (existing && existing.question) {
    chatStore.updateMessage(existing.id, {
      question: { ...existing.question, ...patch },
    })
    return
  }
  chatStore.addMessage({
    role: 'question',
    content: q.question,
    status: 'done',
    question: { ...q, ...patch },
  })
}

function updateQuestionCard(requestId: string, patch: Partial<QuestionPayload>, chatId = currentChatId.value) {
  if (!requestId || !chatId || currentChatId.value !== chatId) return
  const msg = chatStore.messages.find(
    m => m.role === 'question' && m.question?.requestId === requestId
  )
  if (msg && msg.question) {
    chatStore.updateMessage(msg.id, { question: { ...msg.question, ...patch } })
    return
  }
  // 没有本地记录（例如别的设备作答/过期后才收到事件）：用挂起的问题补一条轻量记录
  const pending = pendingQuestionByTask[chatId]
  if (pending && pending.requestId === requestId && (patch.answered || patch.expired)) {
    recordQuestionResult(pending, patch, chatId)
  }
}

/** 把当前对话里还没回答的选择记录标成失效（任务结束/超时/取消时） */
function markQuestionExpired(requestId = '', chatId = currentChatId.value) {
  if (!chatId || currentChatId.value !== chatId) return
  for (const m of [...chatStore.messages]) {
    if (m.role !== 'question' || !m.question) continue
    if (m.question.answered) continue
    if (requestId && m.question.requestId !== requestId) continue
    chatStore.updateMessage(m.id, { question: { ...m.question, expired: true } })
  }
}

function clearPendingQuestion(taskId: string, markExpired = true) {
  if (!taskId) return
  const q = pendingQuestionByTask[taskId]
  delete pendingQuestionByTask[taskId]
  if (markExpired) markQuestionExpired(q?.requestId || '', taskId)
  refreshPendingApprovals()
}

function handleQuestionAnswer(
  q: QuestionPayload,
  answer: { selected: string[]; custom: string; skipped?: boolean },
): boolean {
  const taskId = q.taskId || currentChatId.value
  if (!taskId || q.answered || q.expired) return false
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    showToast('连接已断开，这个选择没发出去，请重连后再选')
    return false
  }
  const skipped = answer.skipped === true
  const selected = skipped
    ? []
    : (answer.selected || []).map(s => String(s).trim()).filter(Boolean)
  const custom = skipped ? '' : String(answer.custom || '').trim()
  if (!skipped && !selected.length && !custom) return false
  const requestId = q.requestId
  // 先落一条轻量结果记录，再关弹窗；不再保留可交互卡片
  recordQuestionResult(q, {
    answered: true, selected, custom, skipped, expired: false,
  }, taskId)
  if (pendingQuestionByTask[taskId]?.requestId === requestId) delete pendingQuestionByTask[taskId]
  if (taskId === currentChatId.value) refreshPendingApprovals()
  ws.send(JSON.stringify({
    type: 'user_question_answer',
    task_id: taskId,
    request_id: requestId,
    selected,
    custom,
    ...(skipped ? { skipped: true } : {}),
  }))
  return true
}

function toConfirmPayload(data: ConfirmInput, fallbackTaskId = ''): ConfirmPayload {
  return {
    taskId: data?.task_id || fallbackTaskId || '',
    requestId: data?.request_id || '',
    toolName: data?.tool_name || '',
    description: data?.description || '',
    toolArgs: data?.tool_args || {},
    ruleLabel: data?.rule_label || '',
  }
}
function rememberPendingConfirm(data: ConfirmInput, fallbackTaskId = ''): ConfirmPayload {
  const p = toConfirmPayload(data, fallbackTaskId)
  if (p.taskId) pendingConfirmsByTask[p.taskId] = p
  return p
}
function showConfirmIfCurrent() {
  const chatId = currentChatId.value
  if (!chatId) {
    showConfirmDialog.value = false
    return
  }
  const p = pendingConfirmsByTask[chatId]
  if (p) {
    confirmData.value = { ...p, taskId: chatId }
    showConfirmDialog.value = true
  } else {
    showConfirmDialog.value = false
  }
}

// 这次操作"本次都允许"以后覆盖的是什么，写给用户看
const confirmRuleLabel = computed(() => confirmData.value.ruleLabel || '')
let lastAutoAllowAt = 0

function handleConfirmAction(confirmed: boolean, allowSession = false) {
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    // 以前这里静默关掉弹窗：用户点了没反应，后端还干等 30 分钟，
    // 下一条命令又弹一次，看起来就是"点了本次都允许还在问"。
    showConfirmDialog.value = false
    showToast('连接已断开，这条确认没发出去，请重连后再操作')
    return
  }
  const taskId = confirmData.value.taskId || currentChatId.value
  if (taskId) delete pendingConfirmsByTask[taskId]
  ws.send(JSON.stringify({
    type: 'tool_confirm_response',
    task_id: taskId || undefined,
    request_id: confirmData.value.requestId,
    tool_name: confirmData.value.toolName,
    confirmed: confirmed,
    allow_session: confirmed && allowSession,
  }))
  showConfirmDialog.value = false
  if (confirmed && allowSession) showToast('本次对话不再询问这类操作')
  refreshPendingApprovals()
}

// 侧边栏
const drawerVisible = ref(false)
// 本会话已放行的规则（可撤销）
const sessionRules = ref<Array<{ rule: string; label: string }>>([])
async function refreshSessionRules() {
  if (!currentChatId.value) {
    sessionRules.value = []
    tempAllowScope.value = ''
    return
  }
  try {
    const r = await settingsStore.apiFetch(`/approvals/rules?task_id=${currentChatId.value}`)
    if (!r.ok) return
    const d = await r.json()
    sessionRules.value = d.rules || []
    const scope = d.temp_allow ? (d.temp_scope || 'all') : ''
    tempAllowScope.value = (scope && TEMP_SCOPE_LABELS[scope as TempAllowScope]) ? (scope as TempAllowScope) : ''
  } catch {
    /* 忽略 */
  }
}
async function revokeSessionRules() {
  if (!currentChatId.value) return
  try {
    if (tempAllowActive.value) {
      await settingsStore.apiFetch('/approvals/temp-allow', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: currentChatId.value, enabled: false, scope: 'all' }),
      })
    }
    await settingsStore.apiFetch(`/approvals/rules?task_id=${currentChatId.value}`, { method: 'DELETE' })
  } catch {
    /* 忽略 */
  }
  sessionRules.value = []
  tempAllowScope.value = ''
  showToast('已撤销，之后每次都会重新问你')
}
// 挂着的审批数（可能来自别的会话）：入口上给个数字，不然用户不知道有事等他
const pendingApprovalCount = ref(0)
async function refreshPendingApprovals() {
  try {
    const r = await settingsStore.apiFetch('/approvals/pending')
    if (!r.ok) return
    const d = await r.json()
    pendingApprovalCount.value = (d.approvals || []).length
  } catch {
    /* 拿不到就保持原值 */
  }
}
// 全局唯一的当前对话 ID：直接读写 store，不再维护第二份（以前本地一份 + store 一份会串台）
const currentChatId = computed({
  get: () => chatStore.currentChatId || '',
  set: (v: string) => { chatStore.currentChatId = v || null },
})

// 动态问候语 - 五个时间点
const greeting = computed(() => {
  const hour = new Date().getHours()
  if (hour >= 5 && hour < 9) return '早上好'
  if (hour >= 9 && hour < 11) return '上午好'
  if (hour >= 11 && hour < 13) return '中午好'
  if (hour >= 13 && hour < 18) return '下午好'
  return '晚上好'
})

let ws: WebSocket | null = null

// 多设备/断点续传需要的客户端标识与序号
const CLIENT_ID_KEY = 'pomeloz-client-id'
const LAST_SEQ_KEY = 'pomeloz-last-seq'
function getClientId(): string {
  try {
    let id = localStorage.getItem(CLIENT_ID_KEY)
    if (!id) {
      id = 'c-' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36)
      localStorage.setItem(CLIENT_ID_KEY, id)
    }
    return id
  } catch {
    return 'default'
  }
}
let lastSeq = 0
try { lastSeq = Number(localStorage.getItem(LAST_SEQ_KEY) || 0) || 0 } catch {}
const seenSeqs = new Set<number>()

// 复制消息 - 兼容移动端
const copyToast = ref('')
let copyToastTimer: ReturnType<typeof setTimeout> | null = null

/** 把后端抛来的原始报错整理成人话，卡片上只留一句能看懂的 */
function errorReason(raw: string): string {
  const text = (raw || '').replace(/^⚠️\s*/, '').trim()
  if (!text) return '任务没能跑完，可以重试一次。'
  const low = text.toLowerCase()
  if (low.includes('all connection attempts failed') || low.includes('connect') || low.includes('timeout') || low.includes('timed out')) {
    return '连不上模型服务：网络到不了它的接口地址。检查代理或换个可用的模型接口后重试。'
  }
  if (low.includes('401') || low.includes('unauthorized') || low.includes('api key')) {
    return '模型说 Key 不对：到「设置 → 模型配置」核对 API Key。'
  }
  if (low.includes('429') || low.includes('rate limit')) {
    return '模型那边限流了，等一会儿再重试。'
  }
  return text.length > 120 ? text.slice(0, 120) + '…' : text
}

function copyMessage(content: string) {
  if (!content) return

  // 优先使用现代 Clipboard API
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(content).then(() => {
      showCopyToast('已复制')
    }).catch(() => {
      fallbackCopy(content)
    })
  } else {
    fallbackCopy(content)
  }
}

// 降级方案：使用 textarea + execCommand
function fallbackCopy(content: string) {
  try {
    const textarea = document.createElement('textarea')
    textarea.value = content
    textarea.style.position = 'fixed'
    textarea.style.left = '-9999px'
    textarea.style.top = '-9999px'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.focus()
    textarea.select()
    const success = document.execCommand('copy')
    document.body.removeChild(textarea)
    if (success) {
      showCopyToast('已复制')
    } else {
      showCopyToast('复制失败')
    }
  } catch {
    showCopyToast('复制失败')
  }
}

function showCopyToast(msg: string) {
  copyToast.value = msg
  if (copyToastTimer) clearTimeout(copyToastTimer)
  copyToastTimer = setTimeout(() => {
    copyToast.value = ''
  }, 1500)
}

// ── 多对话隔离：task_id、快照校准、排队提示 ──

/** 新对话在发出去之前就先定好 task_id：所有 WS 事件据此路由，互不串台 */
function generateTaskId(): string {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID()
    }
  } catch { /* 非安全上下文可能没有 randomUUID */ }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = Math.random() * 16 | 0
    const v = c === 'x' ? r : (r & 0x3 | 0x8)
    return v.toString(16)
  })
}

let queueNoticeId: string | null = null
function clearQueueNotice() {
  if (queueNoticeId) {
    chatStore.removeMessage(queueNoticeId)
    queueNoticeId = null
  }
}
function showQueueNotice(position: number) {
  // 已有排队提示就不要重复堆
  if (queueNoticeId && chatStore.messages.some(m => m.id === queueNoticeId)) return
  const ahead = Math.max(0, (Number(position) || 1) - 1)
  const added = chatStore.addMessage({
    role: 'system',
    content: ahead > 0 ? `⏳ 排队中，前面还有 ${ahead} 个任务…` : '⏳ 排队中，马上开始…',
    status: 'done',
  })
  queueNoticeId = added.id
  // 插到空的「思考中」占位气泡上面，顺序更自然：用户 → 排队提示 → 思考中
  const msgs = chatStore.messages
  const idx = msgs.findIndex(m => m.id === added.id)
  if (idx > 0) {
    const prev = msgs[idx - 1]
    if (prev.role === 'assistant' && prev.status === 'streaming' && !prev.content) {
      msgs.splice(idx, 1)
      msgs.splice(idx - 1, 0, added)
    }
  }
}

function lastAssistantAfterUser(msgs: ChatMessage[]): ChatMessage | null {
  for (let i = msgs.length - 1; i >= 0; i--) {
    if (msgs[i].role === 'user') break
    if (msgs[i].role === 'assistant') return msgs[i]
  }
  return null
}

/** 比较回答文本时忽略末尾空白：后端流式 full_text 常比落盘正文多一个空行 */
function sameAnswerText(a: string | undefined, b: string | undefined): boolean {
  return String(a || '').replace(/\s+$/, '') === String(b || '').replace(/\s+$/, '')
}

async function fetchChatSnapshot(chatId: string) {
  const [msgRes, rtRes] = await Promise.all([
    settingsStore.apiFetch(`/tasks/${chatId}/messages?limit=80`).catch(() => null),
    settingsStore.apiFetch(`/tasks/${chatId}/runtime`).catch(() => null),
  ])
  let messages: ChatMessage[] | null = null
  let meta: { start: number; total: number; hasMore: boolean } | undefined
  if (msgRes && msgRes.ok) {
    const data = await msgRes.json().catch(() => null)
    if (data && Array.isArray(data.messages)) {
      messages = convertTaskMessages(data.messages)
      meta = {
        start: data.start ?? 0,
        total: data.total ?? messages.length,
        hasMore: !!data.has_more,
      }
    }
  }
  let runtime: RuntimeSnapshot | null = null
  if (rtRes && rtRes.ok) runtime = await rtRes.json().catch(() => null)
  return { msgStatus: msgRes?.status ?? 0, messages, meta, runtime }
}

/** 按后端运行时快照恢复当前对话：运行中续上流式占位，等审批重新弹框，已完成就落成静态消息 */
function applyRuntimeState(chatId: string, runtime: RuntimeSnapshot | null) {
  const active = !!(runtime && runtime.active)
  if (runtime && runtime.pending_confirm) {
    rememberPendingConfirm({ ...runtime.pending_confirm, task_id: runtime.pending_confirm.task_id || chatId }, chatId)
  }
  const pendingQ = runtime && runtime.pending_question
    ? toQuestionPayload({ ...runtime.pending_question, task_id: runtime.pending_question.task_id || chatId }, chatId)
    : null
  if (pendingQ && pendingQ.requestId) {
    pendingQuestionByTask[chatId] = pendingQ
  } else if (runtime) {
    delete pendingQuestionByTask[chatId]
  }
  if (active) {
    const stream = runtime.stream
    const msgs = chatStore.messages
    const lastA = lastAssistantAfterUser(msgs)
    const streamText = stream && typeof stream.full_text === 'string' ? stream.full_text : ''
    if (streamText) {
      const lastStreaming = !!lastA && lastA.status === 'streaming'
      if (lastStreaming) {
        if (!sameAnswerText(lastA!.content, streamText)) {
          chatStore.updateMessage(lastA!.id, {
            content: streamText,
            ...(stream?.round !== undefined ? { streamRound: stream.round } : {}),
          })
        }
      } else if (!(lastA && sameAnswerText(lastA.content, streamText))) {
        // 正文已经和运行中的流一致（只差末尾换行）就不要再补一条重复气泡
        chatStore.addMessage({
          role: 'assistant',
          content: streamText,
          status: 'streaming',
          ...(stream?.round !== undefined ? { streamRound: stream.round } : {}),
        })
      }
    }
    if (pendingQ && pendingQ.requestId) {
      // 等用户选选项时，卡片本身就是“进行中”的界面，不再补「思考中」占位
      ensureQuestionCard(pendingQ, chatId)
    } else if (!streamText && (!lastA || lastA.status !== 'streaming')) {
      // 任务还在跑但当前处于工具执行/等待下一轮，补一个占位表示仍在进行
      chatStore.addMessage({ role: 'assistant', content: '', status: 'streaming' })
    }
    chatStore.setStreaming(true)
    chatStore.setTask({
      id: chatId,
      title: '当前任务',
      status: 'running',
      progress: 0,
      currentStep: pendingQ ? '等待你的选择' : (runtime.queued ? '排队中' : '运行中'),
      startTime: Date.now(),
    })
    if (runtime.queued) showQueueNotice(runtime.queue_position || 1)
    else clearQueueNotice()
    isPaused.value = false
  } else {
    chatStore.setStreaming(false)
    chatStore.setTask(null)
    isPaused.value = false
    clearQueueNotice()
    // 本地缓存里可能还留着 streaming 占位（断线/被切后台时），任务已结束就收掉
    finalizeTurn()
    if (runtime) {
      delete pendingConfirmsByTask[chatId]
      // 任务已结束但本地还显示着没回答的选项卡片：标成失效，避免一直可点
      markQuestionExpired('', chatId)
    }
  }
  showConfirmIfCurrent()
}

let chatSyncSeq = 0
let chatSyncRunning = false
let chatSyncQueued: { terminal?: boolean } | null = null
/** 切回/重连/回到前台/任务结束时，用后端任务快照校准当前对话 */
async function syncCurrentChatFromBackend(options: { terminal?: boolean } = {}) {
  const chatId = currentChatId.value
  if (!chatId) return
  // 终态时 task_end / agent_finished / task_update 往往前后脚到：合并成一次校准，
  // 避免前一个请求把后一个请求顶掉、后一个又失败时界面停在半旧状态。
  if (chatSyncRunning) {
    chatSyncQueued = { terminal: !!((chatSyncQueued && chatSyncQueued.terminal) || options.terminal) }
    return
  }
  chatSyncRunning = true
  const seq = ++chatSyncSeq
  try {
    const snap = await fetchChatSnapshot(chatId)
    if (seq !== chatSyncSeq || currentChatId.value !== chatId) return
    const terminal = !!options.terminal
    // 已经收到终态事件，就不能再被一个迟到的 active 快照把界面拉回「执行中」
    const runtime = terminal
      ? {
          ...(snap.runtime || {}),
          active: false,
          state: (snap.runtime && snap.runtime.state) || 'completed',
          pending_confirm: null,
          pending_question: null,
          stream: null,
        }
      : snap.runtime
    const active = !!(runtime && runtime.active)
    const localMsgs = chatStore.messages
    const lastLocalUser = [...localMsgs].reverse().find(m => m.role === 'user')
    const remoteHasLastUser = !lastLocalUser
      || (snap.messages || []).some(m => m.role === 'user' && m.content === lastLocalUser.content)
    // 刚发出去、后端快照里还没落下的本地尾部（优化气泡）不能被旧快照冲掉
    const keepLocalTail = active && !!lastLocalUser && !remoteHasLastUser
      && (Date.now() - (lastLocalUser.timestamp || 0) < 15000)
    if (snap.messages) {
      const localA = lastAssistantAfterUser(localMsgs)
      const remoteA = lastAssistantAfterUser(snap.messages)
      const localHasAnswer = !!localA && !!(localA.content || '').trim()
      const remoteHasLocalAnswer = !localHasAnswer || (snap.messages || []).some(
        m => m.role === 'assistant' && sameAnswerText(m.content, localA!.content),
      )
      const localLen = localHasAnswer ? String(localA!.content || '').replace(/\s+$/, '').length : 0
      const remoteLen = remoteA ? String(remoteA.content || '').replace(/\s+$/, '').length : 0
      // 本地是错误卡片而后端快照还没有错误态（旧后端未持久化、或快照滞后）时，
      // 不能因为错误文案比旁白短就被快照冲掉；后端也已经是错误态则以后端为准。
      const preserveLocalError = !!localA && localA.status === 'error' && (!remoteA || remoteA.status !== 'error')
      // 只有本地回答确实比后端快照更长/快照里还没有时才算「本地领先」；
      // 后端快照只是把它续写得更完整（例如断线后后台跑完）则以后端为准。
      const unsyncedLocalAnswer = localHasAnswer && !remoteHasLocalAnswer && localLen > remoteLen
      const localAhead = preserveLocalError || (!!localA && (
        (active && localA.status === 'streaming'
          && (!remoteA || (localA.content || '').length > (remoteA.content || '').length))
        || unsyncedLocalAnswer
      ))
      if (!keepLocalTail && !localAhead) {
        chatStore.loadMessagesForChat(chatId, snap.messages, snap.meta)
        applySavedRatings()
      }
    }
    if (runtime) {
      applyRuntimeState(chatId, runtime)
    } else if (snap.messages && !keepLocalTail) {
      // 老后端没有 runtime 接口：拿消息快照把静止状态校准一下
      chatStore.setStreaming(false)
      chatStore.setTask(null)
      isPaused.value = false
    }
    if (currentChatId.value === chatId) void refreshCurrentChatTitle(chatId)
  } catch {
    /* 校准失败就保持本地现状，不影响任务本身 */
  } finally {
    chatSyncRunning = false
    if (chatSyncQueued) {
      const queued = chatSyncQueued
      chatSyncQueued = null
      void syncCurrentChatFromBackend(queued)
    }
  }
}

let currentChatLoadSeq = 0

// 新建对话：不取消任何正在运行的任务，旧对话在后台继续跑
function newChat() {
  currentChatLoadSeq++
  chatSyncSeq++
  currentChatTitle.value = ''
  clearQueueNotice()
  clearActiveChatProject()
  chatStore.clearMessages()
  chatStore.setStreaming(false)
  chatStore.setTask(null)
  isPaused.value = false
  showConfirmDialog.value = false
}

// 侧边栏选择对话：不取消任何任务；先拉快照，再按快照恢复运行/审批状态
async function handleSelectChat(chat: { id: string; projectPath?: string; title?: string }) {
  // 先关抽屉：手机上抽屉是全覆盖的，不关就等于"点了没反应"
  drawerVisible.value = false
  const targetId = String(chat?.id || '')
  if (!targetId) return
  // 列表里带了历史标题就先用上，下面拉到快照后再以后端为准补一次
  currentChatTitle.value = typeof chat?.title === 'string' ? chat.title.trim() : ''
  const seq = ++currentChatLoadSeq
  try {
    const snap = await fetchChatSnapshot(targetId)
    if (seq !== currentChatLoadSeq) return
    if (snap.messages) {
      chatStore.loadMessagesForChat(targetId, snap.messages, snap.meta)
      applySavedRatings()
    } else if (snap.runtime && snap.runtime.active) {
      // 刚发起、后端还没落盘的新对话：保留内存里的乐观消息（或本地缓存）
      if (targetId !== chatStore.currentChatId) {
        let local: ChatMessage[] = []
        try {
          const raw = localStorage.getItem('pomeloz-chat-messages-' + targetId)
          if (raw) local = JSON.parse(raw)
        } catch { /* ignore */ }
        chatStore.loadMessagesForChat(targetId, local)
      }
    } else {
      console.error('[PomeloZ] 加载历史对话失败:', snap.msgStatus)
      showToast(
        snap.msgStatus === 401
          ? '还没和电脑配对，去「设置 → 连接手机」'
          : `这条对话打不开（${snap.msgStatus}）`
      )
      return
    }
    syncProjectForChat(chat?.projectPath)
    chatSyncSeq++
    if (snap.runtime) {
      applyRuntimeState(targetId, snap.runtime)
    } else {
      chatStore.setStreaming(false)
      chatStore.setTask(null)
      isPaused.value = false
      clearQueueNotice()
      showConfirmIfCurrent()
      const q = pendingQuestionByTask[targetId]
      if (q) ensureQuestionCard(q, targetId)
    }
    refreshSessionRules()
    if (!currentChatTitle.value) void refreshCurrentChatTitle(targetId)

    // 滚动到底部
    nextTick(() => {
      const container = document.querySelector('.chat-messages')
      if (container) {
        container.scrollTop = container.scrollHeight
      }
    })
  } catch (e) {
    console.error('[PomeloZ] 加载历史对话异常:', e)
  }
}

// 侧边栏新建对话
function handleNewChat() {
  drawerVisible.value = false
  newChat()
}

// ── 运行详情（任务 trace）──
const traceOpen = ref(false)
const traceLoading = ref(false)
const traceData = ref<TraceData | null>(null)
const traceRouteRaw = ref<RouteInfo | null>(null)
const rollbackInfo = ref<RollbackInfo | null>(null)
const checkpoints = ref<CheckpointItem[]>([])
const rollbackBusy = ref(false)

const traceToolEntries = computed(() => (traceData.value?.entries || []).filter((x) => x.tool))
const traceModelEntries = computed(() => (traceData.value?.entries || [])
  .filter(x => x.model_call)
  .map(x => ({ ...(x.model_call || {}), ts: x.ts })))
const traceRoute = computed(() => {
  const r = traceRouteRaw.value
  if (!r || !r.primary) return null
  const modeMap: Record<string, string> = { local: '本地路由', cloud: '云端路由', hybrid: '混合路由' }
  const fallbacks = Array.isArray(r.fallbacks) ? r.fallbacks : []
  return {
    mode_label: modeMap[r.mode || ''] || r.mode || '模型路由',
    primary_label: `${r.primary.provider || '未知服务'}/${r.primary.model || '未设置模型'}`,
    fallbacks_label: fallbacks.map((f) => `${f.provider || '?'}/${f.model || '未设置模型'}`).join(' → '),
    reason: r.reason || '',
  }
})

async function openTrace() {
  if (!currentChatId.value) return
  traceOpen.value = true
  traceLoading.value = true
  traceData.value = null
  traceRouteRaw.value = null
  rollbackInfo.value = null
  checkpoints.value = []
  const taskId = currentChatId.value
  try {
    const [r, c, rt] = await Promise.all([
      settingsStore.apiFetch(`/tasks/${taskId}/trace`),
      settingsStore.apiFetch(`/tasks/${taskId}/checkpoints`),
      settingsStore.apiFetch('/providers/route?task_type=code_generation'),
    ])
    if (r.ok) {
      traceData.value = await r.json()
    } else if (r.status === 404) {
      traceData.value = {
        summary: { tool_calls: 0, tool_time: 0, failed: 0, wall_time: 0, model_calls: 0 },
        entries: [],
      }
    }
    if (c.ok) {
      const d = await c.json()
      checkpoints.value = d.checkpoints || []
      rollbackInfo.value = d.rollback || null
    }
    let route: RouteInfo | null = null
    // 优先用本任务运行时实际记录的路由（可能发生过降级），没有再读当前路由
    const mark = (traceData.value?.entries || []).slice().reverse().find((e) => e.mark === 'model_route')
    if (mark?.detail) {
      try { route = JSON.parse(mark.detail) } catch { route = null }
    }
    if (!route && rt.ok) route = await rt.json()
    traceRouteRaw.value = route
  } catch (e) {
    console.warn('[PomeloZ] 读取运行详情失败', e)
  } finally {
    traceLoading.value = false
  }
}

async function copyDiagnostics() {
  if (!currentChatId.value) return
  try {
    const r = await settingsStore.apiFetch(`/tasks/${currentChatId.value}/diagnostics`)
    if (!r.ok) throw new Error('诊断信息获取失败')
    const diag = await r.json()
    const ok = await copyText(JSON.stringify(diag, null, 2))
    showCopyToast(ok ? '诊断信息已复制（不含对话正文和密钥）' : '复制失败，请重试')
  } catch (e) {
    showCopyToast(errorMessage(e) || '诊断信息获取失败')
  }
}

async function rollbackTaskFiles() {
  if (!currentChatId.value || rollbackBusy.value) return
  const info = rollbackInfo.value
  if (!info?.available) return
  const ok = await confirmDialog(
    `会恢复本任务修改过的 ${info.modified} 个文件，并删除新建的 ${info.created} 个文件${info.skipped ? `（另有 ${info.skipped} 个因过大或位于依赖目录无法自动回滚）` : ''}。\n\n之后本任务里的手工修改会丢失；对话记录不受影响。`,
    '回滚本任务改动的文件？'
  )
  if (!ok) return
  rollbackBusy.value = true
  try {
    const r = await settingsStore.apiFetch(`/tasks/${currentChatId.value}/rollback`, { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(d?.detail || '回滚失败')
    const failed = Array.isArray(d.failed) ? d.failed.length : 0
    const skipped = Array.isArray(d.skipped) ? d.skipped.length : 0
    let msg = `已恢复 ${d.restored ?? 0} 个，删除 ${d.deleted ?? 0} 个`
    if (skipped) msg += `，跳过 ${skipped} 个`
    if (failed) msg += `，失败 ${failed} 个`
    showCopyToast(msg)
    await openTrace()
  } catch (e) {
    showCopyToast(errorMessage(e) || '回滚失败')
  } finally {
    rollbackBusy.value = false
  }
}

async function restoreCheckpoint(cp: CheckpointItem) {
  if (!currentChatId.value) return
  if (!window.confirm(`把这个旧版本恢复到 ${cp.original || '原文件'}？当前内容会被覆盖。`)) return
  try {
    const r = await settingsStore.apiFetch(`/tasks/${currentChatId.value}/checkpoints/restore`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: cp.name }),
    })
    const data = await r.json()
    showCopyToast(r.ok ? '已恢复' : (data.detail || '恢复失败'))
  } catch {
    showCopyToast('恢复失败')
  }
}

function traceArg(e: TraceEntry): string {
  const a = e?.args || {}
  const v = a.path || a.file_path || a.command || a.pattern || a.query || a.tool || a.target || ''
  const s = String(v || '').replace(/\\/g, '/').split('/').filter(Boolean).pop() || String(v || '')
  return s.length > 42 ? s.slice(0, 42) + '…' : s
}

// 重新生成
function regenerate() {
  if (chatStore.isStreaming) return

  // 找到最后一条用户消息的位置
  const messages = chatStore.messages
  let lastUserIndex = -1
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i].role === 'user') {
      lastUserIndex = i
      break
    }
  }

  if (lastUserIndex === -1) return

  const lastUserMsg = messages[lastUserIndex]
  const userContent = lastUserMsg.content
  // 只有本轮内存里的 data URL 能重发；历史里恢复出来的是 /api/uploads 链接，后端不会再收一次
  const reusableImages = (lastUserMsg.images || []).filter(s => s.startsWith('data:'))

  // 移除最后一条用户消息及其后的所有消息（AI回复、工具调用等）
  chatStore.setMessages(messages.slice(0, lastUserIndex))

  // 重新发送
  handleSendWithContent(userContent, reusableImages)
}

// ===== 图片输入（截图 / 拍照）=====
const MAX_IMAGES = 4
const pendingImages = ref<{ id: string; dataUrl: string; name: string }[]>([])
const imageInput = ref<HTMLInputElement | null>(null)
const cameraInput = ref<HTMLInputElement | null>(null)
const imageBusy = ref(false)
const previewSrc = ref('')

/** 输入框右边显示"发送/停止"还是"语音/+" */
const canComposerSend = computed(() =>
  chatStore.isStreaming
  || !!chatStore.inputText.trim()
  || pendingImages.value.length > 0,
)

// 当前对话是否正卡在选项卡片上：允许直接用底部输入框回答（等价于自定义填写）
const activePendingQuestion = computed<QuestionPayload | null>(() => {
  const tid = currentChatId.value
  if (!tid) return null
  const q = pendingQuestionByTask[tid]
  return q && !q.answered && !q.expired ? q : null
})
const composerAnswerTarget = computed<QuestionPayload | null>(() => {
  const q = activePendingQuestion.value
  return q && q.allowCustom !== false ? q : null
})

function answerActiveQuestion(answer: { selected: string[]; custom: string; skipped?: boolean }) {
  const q = activePendingQuestion.value
  if (q) handleQuestionAnswer(q, answer)
}
const composerIsAnswer = computed(() => !!composerAnswerTarget.value && !!chatStore.inputText.trim())
const composerPrimaryAction = computed<'send' | 'answer' | 'stop'>(() => {
  if (composerIsAnswer.value) return 'answer'
  if (chatStore.isStreaming) return 'stop'
  return 'send'
})
const composerPlaceholder = computed(() => {
  if (composerAnswerTarget.value) return '输入自定义回答，或点上面的选项…'
  return voiceSupported.value ? '发消息或按住说话…' : '发消息…'
})

function toggleComposer() {
  composerExpanded.value = !composerExpanded.value
}

function openImagePicker() {
  if (chatStore.isStreaming || imageBusy.value) return
  composerExpanded.value = false
  imageInput.value?.click()
}

/** 面板里的「相机」：手机直接开镜头，桌面退化成选图 */
function pickFromCamera() {
  if (chatStore.isStreaming || imageBusy.value) return
  composerExpanded.value = false
  cameraInput.value?.click()
}

/** 面板里的「相册」 */
function pickFromAlbum() {
  openImagePicker()
}

function openProjectFromComposer() {
  composerExpanded.value = false
  showProjectSelector.value = true
}

function loadImageFile(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => { URL.revokeObjectURL(url); resolve(img) }
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('图片解码失败')) }
    img.src = url
  })
}

/**
 * 手机拍的原图动辄 3~8MB，直接 base64 走 WS 会卡死也会撑爆任务 JSON。
 * 统一缩到长边 1280、JPEG 0.82，通常 100~300KB，截图上的文字依然清晰。
 */
async function compressImage(file: File): Promise<string> {
  const img = await loadImageFile(file)
  const maxSide = 1280
  const scale = Math.min(1, maxSide / Math.max(img.naturalWidth || 1, img.naturalHeight || 1))
  const w = Math.max(1, Math.round((img.naturalWidth || 1) * scale))
  const h = Math.max(1, Math.round((img.naturalHeight || 1) * scale))
  const canvas = document.createElement('canvas')
  canvas.width = w
  canvas.height = h
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas 不可用')
  ctx.fillStyle = '#fff'
  ctx.fillRect(0, 0, w, h)
  ctx.drawImage(img, 0, 0, w, h)
  return canvas.toDataURL('image/jpeg', 0.82)
}

async function onImagePicked(e: Event) {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files || [])
  input.value = ''
  if (!files.length) return
  imageBusy.value = true
  try {
    for (const f of files) {
      if (pendingImages.value.length >= MAX_IMAGES) {
        showToast(`一次最多 ${MAX_IMAGES} 张`)
        break
      }
      if (!f.type.startsWith('image/')) continue
      try {
        const dataUrl = await compressImage(f)
        pendingImages.value.push({
          id: Date.now().toString(36) + Math.random().toString(36).slice(2),
          dataUrl,
          name: f.name || 'image.jpg',
        })
      } catch {
        showToast('这张图片处理失败，换一张试试')
      }
    }
  } finally {
    imageBusy.value = false
  }
}

function removePendingImage(id: string) {
  pendingImages.value = pendingImages.value.filter(i => i.id !== id)
}

function absImageUrl(src: string): string {
  if (!src) return ''
  if (src.startsWith('data:') || src.startsWith('http')) return src
  const base = (settingsStore.backendUrl || '').replace(/\/$/, '')
  // 附件已不再公开：<img> 无法带自定义头，走同下载接口的 ?token= 鉴权
  if (src.startsWith('/api/uploads/') && settingsStore.apiToken) {
    const sep = src.includes('?') ? '&' : '?'
    return `${base}${src}${sep}token=${encodeURIComponent(settingsStore.apiToken)}`
  }
  return `${base}${src}`
}

function previewImage(src: string) {
  previewSrc.value = absImageUrl(src)
}

let isConnecting = false
let lastWsFrameAt = 0
let wsLivenessTimer: number | null = null
const WS_SILENT_TIMEOUT_MS = 45000
const SEND_TIMEOUT_MS = 8000
const sendReconcileTimers = new Set<number>()

function sleep(ms: number) {
  return new Promise(resolve => setTimeout(resolve, ms))
}

/** 通过 HTTP 发送用户消息：有响应确认 + 超时重试，message_id 保证重试不会建两个任务 */
async function postUserMessage(
  taskId: string,
  messageId: string,
  text: string,
  imgs: string[],
  names: string[],
): Promise<Record<string, unknown>> {
  const payload = JSON.stringify({
    type: 'user_message',
    content: text,
    message_id: messageId,
    images: imgs.map((d, i) => ({ data: d, name: names[i] || 'image.jpg' })),
    task_id: taskId,
    client_id: getClientId(),
    project_path: activeChatProjectPath.value || projectStore.currentProject?.path,
    deep_thinking: deepThinking.value,
    web_search: webSearch.value,
  })
  let lastError: unknown = null
  for (let attempt = 0; attempt < 3; attempt++) {
    const ctrl = new AbortController()
    const timer = setTimeout(() => ctrl.abort(), SEND_TIMEOUT_MS)
    let fatal = false
    try {
      const res = await settingsStore.apiFetch(`/tasks/${taskId}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        signal: ctrl.signal,
      })
      clearTimeout(timer)
      if (res.ok) return await res.json().catch(() => ({ ok: true }))
      let detail = ''
      try {
        const d = await res.json()
        detail = d?.detail || d?.error || ''
      } catch { /* 非 JSON 错误体 */ }
      if (res.status >= 400 && res.status < 500 && res.status !== 408 && res.status !== 429) {
        fatal = true
        throw new Error(detail || `发送失败（${res.status}）`)
      }
      lastError = new Error(detail || `发送失败（${res.status}）`)
    } catch (e) {
      clearTimeout(timer)
      lastError = errorName(e) === 'AbortError' ? new Error('发送超时') : e
      if (fatal) break
    }
    if (attempt < 2) await sleep(attempt === 0 ? 500 : 1200)
  }
  throw lastError || new Error('消息发送失败')
}

/** 真正发送并维护本地消息状态：确认前显示“发送中”，失败显示重试入口 */
async function deliverUserMessage(
  taskId: string,
  messageId: string,
  userMsgId: string,
  assistantId: string,
  text: string,
  imgs: string[],
  names: string[],
) {
  try {
    await postUserMessage(taskId, messageId, text, imgs, names)
    if (chatStore.currentChatId === taskId) {
      chatStore.updateMessage(userMsgId, { sendStatus: 'sent' })
    }
    // 发送确认后如果 WS 恰好断了，马上补建连接；接收事件靠 WS，不靠发送链路
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      if (!isConnecting) connectWebSocket()
    }
    // 若事件没送到（半开连接等），稍后拉一次快照兜底，任务仍会在后台继续跑
    const timer = window.setTimeout(() => {
      sendReconcileTimers.delete(timer)
      if (componentUnmounted) return
      if (chatStore.currentChatId === taskId && chatStore.isStreaming) {
        void syncCurrentChatFromBackend()
      }
    }, 2500)
    sendReconcileTimers.add(timer)
  } catch (e) {
    if (chatStore.currentChatId === taskId) {
      chatStore.updateMessage(userMsgId, { sendStatus: 'failed' })
      const ph = chatStore.messages.find(m => m.id === assistantId)
      if (ph && ph.role === 'assistant' && ph.status === 'streaming' && !ph.content) {
        chatStore.removeMessage(assistantId)
      }
      const stillStreaming = chatStore.messages.some(m => m.role === 'assistant' && m.status === 'streaming')
      if (!stillStreaming) {
        chatStore.setStreaming(false)
        chatStore.setTask(null)
      }
    }
    showToast(errorMessage(e) && errorMessage(e) !== '消息发送失败' ? errorMessage(e) : '消息没发出去，点消息下方重试')
  }
}

function handleSendWithContent(text: string, imagesOverride?: string[]) {
  const imgs = imagesOverride !== undefined
    ? [...imagesOverride]
    : pendingImages.value.map(i => i.dataUrl)
  const names = imagesOverride !== undefined
    ? imagesOverride.map(() => 'image.jpg')
    : pendingImages.value.map(i => i.name)
  if (!text.trim() && !imgs.length) return

  // 新对话的第一条消息：前端先生成 task_id 再发，后端和前端从第一帧起就能按它路由，
  // 不会被另一个对话的迟到事件串台。
  let taskId = chatStore.currentChatId
  if (!taskId) {
    taskId = generateTaskId()
    chatStore.currentChatId = taskId
    currentChatTitle.value = ''
  }
  delete pendingConfirmsByTask[taskId]
  delete pendingQuestionByTask[taskId]
  clearQueueNotice()
  showConfirmDialog.value = false

  chatStore.setTask(null)
  const messageId = generateTaskId()
  const userMsg = chatStore.addMessage({
    role: 'user',
    content: text,
    images: imgs.length ? imgs : undefined,
    sendStatus: 'sending',
    messageId,
  })
  chatStore.inputText = ''
  pendingImages.value = []
  nextTick(() => resetInputHeight())

  // 立即创建空的 assistant 消息，显示思考中动画
  const placeholder = chatStore.addMessage({
    role: 'assistant',
    content: '',
    status: 'streaming',
  })
  chatStore.setStreaming(true)

  void deliverUserMessage(taskId, messageId, userMsg.id, placeholder.id, text, imgs, names)
}

/** 点击“发送失败”的本地用户消息：复用原 message_id 重试，后端会幂等去重 */
function retryFailedMessage(msg: ChatMessage) {
  if (msg.role !== 'user' || msg.sendStatus !== 'failed' || chatStore.isStreaming) return
  let taskId = chatStore.currentChatId
  if (!taskId) {
    taskId = generateTaskId()
    chatStore.currentChatId = taskId
    currentChatTitle.value = ''
  }
  const messageId = msg.messageId || generateTaskId()
  chatStore.updateMessage(msg.id, { sendStatus: 'sending', messageId })
  const placeholder = chatStore.addMessage({
    role: 'assistant',
    content: '',
    status: 'streaming',
  })
  chatStore.setStreaming(true)
  const imgs = msg.images || []
  void deliverUserMessage(taskId, messageId, msg.id, placeholder.id, msg.content, imgs, imgs.map(() => 'image.jpg'))
}

const userNearBottom = ref(true)

function onScroll() {
  if (!messagesContainer.value) return
  const el = messagesContainer.value
  userNearBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 100
}

async function loadEarlier() {
  if (!currentChatId.value || chatStore.loadingHistory || !chatStore.hasMoreHistory) return
  chatStore.loadingHistory = true
  const el = messagesContainer.value
  // 记住"拉之前的位置"，插到前面后把滚动条补回来，视觉上不跳
  const prevHeight = el ? el.scrollHeight : 0
  const prevTop = el ? el.scrollTop : 0
  try {
    const r = await settingsStore.apiFetch(
      `/tasks/${currentChatId.value}/messages?before=${chatStore.historyStart}&limit=60`
    )
    if (!r.ok) {
      showToast(r.status === 401 ? '还没和电脑配对' : '加载更早的消息失败')
      return
    }
    const data = await r.json()
    const earlier = convertTaskMessages(data.messages || [])
    chatStore.prependEarlier(earlier, {
      start: data.start ?? 0,
      hasMore: !!data.has_more,
    })
    await nextTick()
    if (el) {
      el.scrollTop = prevTop + (el.scrollHeight - prevHeight)
    }
  } catch (e) {
    console.error('[PomeloZ] 加载更早消息失败:', e)
    showToast('加载更早的消息失败')
  } finally {
    chatStore.loadingHistory = false
  }
}

function scrollToBottom(force = false) {
  nextTick(() => {
    if (messagesContainer.value && (force || userNearBottom.value)) {
      messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight
    }
  })
}

watch(() => chatStore.messages.length, async () => {
  // 只在用户在底部附近时才自动滚动
  if (userNearBottom.value) scrollToBottom()
  await nextTick()
  if (messagesContainer.value) {
    renderMermaid(messagesContainer.value)
    renderECharts(messagesContainer.value)
  }
})
watch(() => {
  const last = chatStore.messages[chatStore.messages.length - 1]
  return last?.content?.length || 0
}, async () => {
  // 只在用户在底部附近时才自动滚动
  if (userNearBottom.value) scrollToBottom()
  // 流式结束后再渲染图表
  const last = chatStore.messages[chatStore.messages.length - 1]
  if (last && last.status === 'done' && messagesContainer.value) {
    await nextTick()
    renderMermaid(messagesContainer.value)
    renderECharts(messagesContainer.value)
  }
})

// 监听状态变化（streaming → done），触发图表渲染
watch(() => {
  const last = chatStore.messages[chatStore.messages.length - 1]
  return last?.status
}, async (newStatus) => {
  if (newStatus === 'done' && messagesContainer.value) {
    await nextTick()
    await new Promise(r => setTimeout(r, 100))
    renderMermaid(messagesContainer.value)
    renderECharts(messagesContainer.value)
  }
})

const textareaRef = ref<HTMLTextAreaElement>()
const inputFooterRef = ref<HTMLElement>()
let footerRO: ResizeObserver | null = null

// ============ 前端版本自检 ============
// 手机页面常年挂在后台，改了前端也不会重新加载，看起来像"修了没生效"。
// 这里定期问后端当前 bundle 名，变了就在顶部提示刷新（不自动刷，免得正打字时被打断）。
const staleBuild = ref(false)
let knownBuild = ''
let buildTimer = 0

/** 这个页面实际加载的是哪个 bundle。
 *  不能拿"第一次问到的服务端构建"当基线：旧页面第一次问到的已经是新构建，
 *  会误判成"我就是最新的"，提示永远不出现。 */
function loadedBuild(): string {
  const s = document.querySelector('script[type="module"][src*="/assets/index-"]') as HTMLScriptElement | null
  const m = s?.src.match(/index-([A-Za-z0-9_-]+)\.js/)
  return m ? `index-${m[1]}.js` : ''
}

async function checkFrontendBuild() {
  try {
    const r = await settingsStore.apiFetch('/build')
    if (!r.ok) return
    const data = await r.json().catch(() => null)
    const build = (data && data.build) || ''
    if (!build) return
    if (!knownBuild) {
      // 优先用页面真实加载的那个；开发模式（vite 直接跑 ts）没有这个标签，才退回"第一次问到的"
      knownBuild = loadedBuild() || build
      if (knownBuild === build) return
    }
    if (build !== knownBuild) staleBuild.value = true
  } catch {
    /* 后端没起来时不管，连上了自然会再查 */
  }
}
function reloadForBuild() {
  window.location.reload()
}
function onVisibilityForBuild() {
  if (document.visibilityState === 'visible') void checkFrontendBuild()
}

// 切后台/息屏再回来：WebSocket 可能刚断过，任务也可能在后台跑完或卡在审批。
// 断开重连、补一次任务快照，保证看到的是最新完整回答而不是半截。
let lastVisibilitySync = 0
function onVisibilityForChat() {
  if (document.visibilityState !== 'visible') return
  void refreshPendingApprovals()
  // 切后台回来先检查连接是否已经静默超时（手机锁屏时连接常处于半开）
  if (ws && ws.readyState === WebSocket.OPEN && lastWsFrameAt && Date.now() - lastWsFrameAt > WS_SILENT_TIMEOUT_MS) {
    reconnectNow()
  } else if (!ws || ws.readyState !== WebSocket.OPEN) {
    if (!isConnecting) connectWebSocket()
  }
  const now = Date.now()
  if (now - lastVisibilitySync > 800) {
    lastVisibilitySync = now
    void syncCurrentChatFromBackend()
  }
}

// ============ 软键盘适配 ============
// 视口/键盘的换算与落 DOM 都在 utils/viewport.ts，由 App.vue 全局装一次
// （设置页、历史抽屉的输入框也吃这套，不能只护着聊天页）。
// 这里只负责"键盘刚弹出来"时把消息滚到底。
function onKeyboardChange(e: Event) {
  const detail = (e as CustomEvent).detail as { open?: boolean } | undefined
  if (detail?.open) scrollToBottom()
}
function onTextareaFocus() {
  // 开始打字就收起展开面板，别挡着消息
  composerExpanded.value = false
  // 键盘动画结束后再滚一次，保证输入框和最新消息都在可视区
  setTimeout(() => { scrollToBottom() }, 260)
}

function autoResize() {
  const ta = textareaRef.value
  if (!ta) return
  ta.style.height = 'auto'
  const h = Math.min(ta.scrollHeight, 100)
  ta.style.height = h + 'px'
}
function resetInputHeight() {
  const ta = textareaRef.value
  if (ta) ta.style.height = 'auto'
}

function connectWebSocket() {
  if (isConnecting) {
    return
  }
  isConnecting = true

  // 智能检测后端地址：如果没配，用当前页面地址
  let backendUrl = settingsStore.backendUrl
  if (!backendUrl || backendUrl === '') {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    backendUrl = proto + '//' + window.location.host
  } else if (typeof window !== 'undefined') {
    const host = window.location.hostname
    if (host !== 'localhost' && host !== '127.0.0.1' && backendUrl.includes('localhost')) {
      backendUrl = backendUrl.replace('localhost', host).replace('127.0.0.1', host)
    }
  }
  const wsUrl = backendUrl.replace('http://', 'ws://').replace('https://', 'wss://')
    + `/ws?client_id=${encodeURIComponent(getClientId())}&last_seq=${lastSeq}`
    + (settingsStore.apiToken ? `&token=${encodeURIComponent(settingsStore.apiToken)}` : '')

  // 关闭旧连接
  if (ws) {
    try { ws.close() } catch {}
  }

  const newWs = new WebSocket(wsUrl)
  ws = newWs

  newWs.onopen = () => {
    if (ws !== newWs) return
    isConnecting = false
    reconnectAttempts = 0  // 连接成功重置计数
    lastWsFrameAt = Date.now()
    chatStore.setConnected(true)
    // 重连成功后先对当前对话做一次快照校准，把断线期间完成/漏掉的回答补齐
    void syncCurrentChatFromBackend()
  }

  newWs.onmessage = (event) => {
    lastWsFrameAt = Date.now()
    try {
      const data = JSON.parse(event.data)
      // 后端重启后 seq 从 1 重新计数：本地若还记着重启前更大的 lastSeq/seenSeqs，
      // 新事件会被整段当成「重复帧」丢掉，界面就一直是旧的「执行中」。
      if (data.type === 'connected') {
        const currentSeq = Number(data.current_seq) || 0
        if (lastSeq > currentSeq) {
          seenSeqs.clear()
          lastSeq = currentSeq
          try { localStorage.setItem(LAST_SEQ_KEY, String(lastSeq)) } catch {}
        }
      }
      // 同一客户端重连时后端会补发 last_seq 之后的消息，这里按 seq 去重
      if (typeof data.seq === 'number') {
        if (seenSeqs.has(data.seq)) return
        seenSeqs.add(data.seq)
        if (seenSeqs.size > 2000) seenSeqs.clear()
        if (data.seq > lastSeq) {
          lastSeq = data.seq
          try { localStorage.setItem(LAST_SEQ_KEY, String(lastSeq)) } catch {}
        }
      }
      handleWsMessage(data)
    } catch {
      console.warn('WS收到非JSON消息:', event.data?.slice(0, 100))
    }
  }

  newWs.onclose = () => {
    // 已经被主动替换掉的旧连接：不要影响新连接的状态和重连计时
    if (ws !== newWs) return
    isConnecting = false
    chatStore.setConnected(false)
    // 指数退避重连：1s→2s→5s→10s→30s
    reconnectAttempts++
    const delays = [1000, 2000, 5000, 10000, 30000]
    const delay = delays[Math.min(reconnectAttempts - 1, delays.length - 1)]
    if (reconnectTimer) clearTimeout(reconnectTimer)
    reconnectTimer = setTimeout(() => {
      if (ws === newWs && !componentUnmounted) {
        connectWebSocket()
      }
    }, delay)
  }

  newWs.onerror = () => {
    try { newWs.close() } catch {}
  }
}

/** 立即重连：用于心跳超时（连接半开，send 不报错但已经收不到任何消息） */
function reconnectNow() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  isConnecting = false
  const old = ws
  ws = null
  chatStore.setConnected(false)
  if (old) {
    try { old.close() } catch {}
  }
  connectWebSocket()
}

/** 心跳看门狗：服务端每 15 秒会发 ping，超过 45 秒没收到任何帧就判定半开并重连 */
function checkWsLiveness() {
  if (componentUnmounted) return
  if (document.visibilityState === 'hidden') return
  if (ws && ws.readyState === WebSocket.OPEN) {
    if (lastWsFrameAt && Date.now() - lastWsFrameAt > WS_SILENT_TIMEOUT_MS) {
      reconnectNow()
    }
  } else if (!ws || (ws.readyState !== WebSocket.OPEN && ws.readyState !== WebSocket.CONNECTING)) {
    if (!isConnecting) connectWebSocket()
  }
}

/* 任务结束后拿后端存档校准最后一条回答。
   手机走 relay，弱网/切后台时流式帧会被丢掉；正常帧里的 full_text 已经能自愈，
   但如果丢的正好是最后一帧，就只能靠这里补。只补最后一条 assistant，
   不动其他消息，避免把滚动位置、评分和工具卡片顺序搞乱。 */

/* 一轮结束收尾：
   1) 这一轮里所有还挂着 streaming 的 assistant 气泡都要落成 done——
      中间旁白气泡以前不会收尾，会一直停在"正在输出"的样式上；
   2) 发消息时预放的"思考中"占位气泡如果一直没等到内容（例如任务直接报错走 error 分支），
      就移除掉，不能让它永远显示「思考中」。 */
function finalizeTurn(options?: { cancel?: boolean }) {
  const msgs = chatStore.messages
  const cancel = !!options?.cancel
  // 任务结束时仍在 running 的工具卡片不能一直转圈：收尾成「已取消」或「失败」
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i]
    if (m.role === 'user') break
    if (m.role === 'tool' && m.toolStatus === 'running') {
      chatStore.updateMessage(m.id, cancel
        ? { toolStatus: 'cancelled', toolResult: m.toolResult || '任务已取消，这次调用没有执行完。' }
        : { toolStatus: 'error', toolResult: m.toolResult || '任务已结束，这次工具调用没有返回结果。' })
    }
  }
  const emptyIds: string[] = []
  let cancelledNotice = false
  for (let i = msgs.length - 1; i >= 0; i--) {
    const m = msgs[i]
    if (m.role === 'user') break
    if (m.role !== 'assistant') continue
    if (m.status === 'streaming') {
      if (!m.content && !m.thinking) {
        emptyIds.push(m.id)
        if (cancel) cancelledNotice = true
      } else {
        chatStore.updateMessage(m.id, { status: 'done' })
      }
    }
  }
  for (const id of emptyIds) chatStore.removeMessage(id)
  if (cancel && cancelledNotice) {
    chatStore.addMessage({ role: 'system', content: '（任务已取消）', status: 'done' })
  }
  chatStore.setStreaming(false)
  chatStore.setTask(null)
}

function handleWsMessage(data: WsInboundMessage) {  // 心跳：收到服务端ping立即回pong
  if (data.type === 'ping') {
    try { ws?.send(JSON.stringify({ type: 'pong' })) } catch {}
    return
  }

  // 只把"当前对话"的事件写进界面。
  // 多任务并发后，另一个对话的事件绝不能改当前视图（包括不能改 currentChatId /
  // isStreaming，也不能把它的 agent_finished 当成当前回答结束）。
  const incomingTask = data.task_id
  const currentTaskId = chatStore.currentChatId
  if (incomingTask && incomingTask !== currentTaskId) {
    if (data.type === 'tool_confirm') {
      // 别的对话在等审批：先暂存，切过去再弹框；顶部入口数字也要更新
      rememberPendingConfirm(data, incomingTask)
      refreshPendingApprovals()
    } else if (data.type === 'tool_confirm_expired') {
      const rid = data.request_id
      const p = pendingConfirmsByTask[incomingTask]
      if (p && (!rid || p.requestId === rid)) delete pendingConfirmsByTask[incomingTask]
      refreshPendingApprovals()
    } else if (data.type === 'user_question') {
      // 别的对话在等用户选选项：暂存，切过去或重连时恢复成卡片
      const q = toQuestionPayload({ ...data, task_id: incomingTask }, incomingTask)
      if (q.requestId) pendingQuestionByTask[incomingTask] = q
      refreshPendingApprovals()
    } else if (data.type === 'user_question_answered' || data.type === 'user_question_expired') {
      const q = pendingQuestionByTask[incomingTask]
      if (q && (!data.request_id || q.requestId === data.request_id)) {
        delete pendingQuestionByTask[incomingTask]
      }
      refreshPendingApprovals()
    } else if (
      data.type === 'task_cancelled'
      || data.type === 'agent_finished'
      || data.type === 'task_end'
      || data.type === 'error'
      || (data.type === 'task_update' && (data.status === 'completed' || data.status === 'failed'))
    ) {
      delete pendingConfirmsByTask[incomingTask]
      delete pendingQuestionByTask[incomingTask]
      refreshPendingApprovals()
    }
    return
  }

  switch (data.type) {
    case 'task_start':
      // 不再无条件把 currentChatId 改成 task_start 的 task_id：
      // 新对话在发送前就已经定好 task_id，这里只负责清掉排队提示。
      clearQueueNotice()
      if (data.task_id && !currentChatId.value) {
        currentChatId.value = data.task_id
      }
      if (data.title && data.title !== '当前任务') currentChatTitle.value = data.title
      break
    case 'task_queued':
      chatStore.setStreaming(true)
      showQueueNotice(data.position || 1)
      chatStore.setTask({
        id: data.task_id || currentChatId.value || 'current',
        title: data.title || '当前任务',
        status: 'running',
        progress: 0,
        currentStep: '排队中',
        startTime: Date.now(),
      })
      break
    case 'message_start': {
      clearQueueNotice()
      // 发消息时已经预放过一条空的占位气泡，别再加一条（重复气泡会多出一个「思考中」）
      const tail = chatStore.messages[chatStore.messages.length - 1]
      if (!(tail && tail.role === 'assistant' && tail.status === 'streaming' && !tail.content)) {
        chatStore.addMessage({
          role: 'assistant',
          content: '',
          status: 'streaming',
        })
      }
      chatStore.setStreaming(true)
      break
    }
    case 'thinking_chunk': {
      // 思考内容只在第一条空的assistant消息上显示，不是每条都显示
      const lastA = chatStore.messages[chatStore.messages.length - 1]
      if (lastA && lastA.role === 'assistant' && lastA.status === 'streaming' && !lastA.content) {
        if (!lastA.thinkingStartedAt) {
          chatStore.updateMessage(lastA.id, { thinkingStartedAt: Date.now() })
        }
        chatStore.updateMessage(lastA.id, { thinking: (lastA.thinking || '') + data.content })
      }
      break
    }
    case 'message_chunk': {
      clearQueueNotice()
      const plan = planChunk(chatStore.messages, data)
      const editSummary = data.edit_summary || undefined
      if (plan.action === 'create') {
        chatStore.addMessage({
          role: 'assistant',
          content: plan.content,
          status: 'streaming',
          streamRound: plan.round,
          ...(editSummary ? { editSummary } : {}),
        })
      } else if (plan.action === 'replace') {
        const cur = chatStore.messages.find(m => m.id === plan.id)
        const patch: Partial<ChatMessage> = { content: plan.content }
        if (editSummary) patch.editSummary = editSummary
        if (cur && !cur.thinkingEndAt) patch.thinkingEndAt = Date.now()
        // 认领的是预放的占位气泡时，把这一轮的轮次编号补上
        if (cur && cur.streamRound === undefined && plan.round !== undefined) patch.streamRound = plan.round
        chatStore.updateMessage(plan.id, patch)
      } else {
        const cur = chatStore.messages.find(m => m.id === plan.id)
        if (cur && !cur.thinkingEndAt) {
          chatStore.updateMessage(plan.id, { thinkingEndAt: Date.now() })
        }
        chatStore.appendToMessage(plan.id, plan.content)
        if (editSummary) chatStore.updateMessage(plan.id, { editSummary })
      }
      chatStore.setStreaming(true)
      break
    }
    case 'message_end': {
      const last = chatStore.messages[chatStore.messages.length - 1]
      if (last) chatStore.updateMessage(last.id, { status: 'done' })
      chatStore.setStreaming(false)
      chatStore.setTask(null)
      break
    }
    case 'tool_call':
      chatStore.addMessage({
        role: 'tool',
        content: '',
        toolName: data.tool,
        toolArgs: data.args || {},
        toolResult: '',
        toolStatus: 'running',
        toolCallId: data.call_id || '',
        toolFilePath: data.file_path || '',
      })
      break
    case 'tool_result': {
      let targetTool = null
      if (data.call_id) {
        targetTool = chatStore.messages.find(m => m.role === 'tool' && m.toolCallId === data.call_id && m.toolStatus === 'running')
      }
      if (!targetTool) {
        // 找不到匹配的tool卡片，跳过（不挂错）
        console.warn('tool_result找不到对应卡片:', data.call_id)
        break
      }
      if (targetTool) {
        chatStore.updateMessage(targetTool.id, {
          toolResult: data.result,
          // 工具跑完了 ≠ 事情成功了：被纪律拦下/报错要如实显示，不能一律写「完成」
          toolStatus: data.denied || data.refused ? 'denied'
            : data.ok === false ? 'error'
            : 'success',
          toolElapsed: data.elapsed || 0,
        })
      }
      break
    }
    case 'tool_confirm':
      // 危险操作需要用户确认：记到所属对话名下，切到那个对话时才弹
      rememberPendingConfirm(data, currentChatId.value)
      showConfirmIfCurrent()
      refreshPendingApprovals()
      break
    case 'tool_auto_allowed':
      // 规则生效后会连续放行很多条，别每条都弹一次 toast，否则从"不断问"变成"不断弹"
      if (Date.now() - lastAutoAllowAt > 5000) {
        lastAutoAllowAt = Date.now()
        showToast(`已按「${data.rule_label || '本次对话允许'}」直接放行`)
      }
      break
    case 'tool_rule_added':
      showToast(`本次会话不再询问：${data.rule_label || data.rule}`)
      refreshSessionRules()
      break
    case 'tool_confirm_expired': {
      // 后端等太久（30 分钟）没等到人，按拒绝继续 —— 必须让用户看见，不能静默
      const tid = data.task_id || currentChatId.value
      if (tid) delete pendingConfirmsByTask[tid]
      if (showConfirmDialog.value && (!data.request_id || confirmData.value.requestId === data.request_id)) {
        showConfirmDialog.value = false
      }
      refreshPendingApprovals()
      showToast('审批等待超时（30 分钟），该操作已跳过')
      break
    }
    case 'user_question': {
      const tid = data.task_id || currentChatId.value
      if (!tid) break
      const q = toQuestionPayload({ ...data, task_id: tid }, tid)
      if (!q.requestId) break
      pendingQuestionByTask[tid] = q
      if (currentChatId.value === tid) {
        ensureQuestionCard(q, tid)
        chatStore.setStreaming(true)
        chatStore.setTask({
          id: tid,
          title: '当前任务',
          status: 'running',
          progress: 0,
          currentStep: '等待你的选择',
          startTime: Date.now(),
        })
      }
      refreshPendingApprovals()
      break
    }
    case 'user_question_answered': {
      const tid = data.task_id || currentChatId.value
      if (tid && currentChatId.value === tid) {
        // 先记录再清 pending：跨设备作答时也能用 pending 里的题干补一条结果记录
        updateQuestionCard(data.request_id || '', {
          answered: true,
          skipped: data.skipped === true,
          selected: Array.isArray(data.selected) ? data.selected.map((s) => String(s)) : [],
          custom: typeof data.custom === 'string' ? data.custom : '',
          expired: false,
        }, tid)
        chatStore.setStreaming(true)
        chatStore.setTask({
          id: tid,
          title: '当前任务',
          status: 'running',
          progress: 0,
          currentStep: '继续处理',
          startTime: Date.now(),
        })
      }
      if (tid && pendingQuestionByTask[tid]?.requestId === data.request_id) {
        delete pendingQuestionByTask[tid]
      }
      refreshPendingApprovals()
      break
    }
    case 'user_question_expired': {
      const tid = data.task_id || currentChatId.value
      if (tid) {
        if (currentChatId.value === tid) {
          if (data.request_id) {
            updateQuestionCard(data.request_id || '', {
              answered: false, expired: true, selected: [], custom: '', skipped: false,
            }, tid)
          }
          markQuestionExpired(data.request_id || '', tid)
          showToast('选项等待超时，任务继续执行')
        }
        const pq = pendingQuestionByTask[tid]
        if (pq && (!data.request_id || pq.requestId === data.request_id)) {
          delete pendingQuestionByTask[tid]
        }
      }
      refreshPendingApprovals()
      break
    }
    case 'history_gap':
      // 断线太久，补发队列里中间那段已经没了。不提示的话用户会以为 AI 就回了这几句
      chatStore.addMessage({
        role: 'tool',
        content: '',
        toolName: '网络中断',
        toolResult: `断线期间有 ${(data.to || 0) - (data.from || 0) + 1} 条输出没能补发，中间那段看不到。正在从后端重新同步完整内容…`,
        toolStatus: 'error',
        toolCallId: '',
        toolFilePath: '',
      })
      void syncCurrentChatFromBackend()
      break
    case 'task_end': {
      clearQueueNotice()
      clearPendingQuestion(currentChatId.value || '')
      finalizeTurn()
      void syncCurrentChatFromBackend({ terminal: true })
      break
    }
    case 'agent_finished': {
      clearQueueNotice()
      delete pendingConfirmsByTask[currentChatId.value || '']
      clearPendingQuestion(currentChatId.value || '')
      showConfirmDialog.value = false
      finalizeTurn()
      void syncCurrentChatFromBackend({ terminal: true })
      break
    }
    case 'task_update':
      // 只带 title 的进度事件（后台自动起标题）不能把已完成/失败的任务状态重置成 running
      if (data.title && data.status === undefined && data.progress === undefined && data.current_step === undefined) {
        const cur = chatStore.currentTask
        // 任务已结束（currentTask 已被 finalizeTurn 清空）时，后台补发的标题事件只更新历史标题，
        // 绝不能凭空新建一个 running 任务把界面拉回「执行中」。
        if (cur) chatStore.setTask({ ...cur, title: data.title })
        currentChatTitle.value = data.title
        break
      }
      if (data.title && data.title !== '当前任务' && (!data.task_id || String(data.task_id) === currentChatId.value)) {
        currentChatTitle.value = data.title
      }
      chatStore.setTask({
        id: String(data.task_id || data.seq || 'current'),
        title: data.title || '当前任务',
        status: (data.status || 'running') as TaskStatus,
        progress: data.progress || 0,
        currentStep: data.current_step || '',
        startTime: Date.now(),
      })
      if (data.status === 'completed' || data.status === 'failed') {
        clearQueueNotice()
        // 任务收尾时把"重试中"之类的过程提示一并收掉，别留在聊天记录里
        for (const m of [...chatStore.messages]) {
          if (m.transient) chatStore.removeMessage(m.id)
        }
        delete pendingConfirmsByTask[currentChatId.value || '']
        clearPendingQuestion(currentChatId.value || '')
        showConfirmDialog.value = false
        finalizeTurn()
        void syncCurrentChatFromBackend({ terminal: true })
      } else if (data.status === 'running') {
        clearQueueNotice()
      }
      break
    case 'retrying':
      chatStore.addMessage({
        role: 'system',
        content: `⏳ ${data.reason}，正在重试 (${data.attempt}/${data.max})，等待 ${data.delay} 秒...`,
      })
      break
    case 'status':
      // 后端状态提示（连接中断重试、任务超时、断点恢复等）
      // 这类提示是过程性的：合并成同一条就地更新，否则重试 3 次会在聊天里堆 3 条红色横幅
      if (data.message) {
        const last = chatStore.messages[chatStore.messages.length - 1]
        if (last && last.role === 'system' && last.transient) {
          chatStore.updateMessage(last.id, { content: data.message })
        } else {
          chatStore.addMessage({ role: 'system', content: data.message, transient: true })
        }
      }
      break
    case 'task_cancelled':
      // 点取消时本地已经收尾过了；如果用户随后立刻发了新任务（正在流式），
      // 迟到的旧任务取消事件不能把新任务的占位/状态一起清掉。
      if (!chatStore.isStreaming) {
        clearQueueNotice()
        delete pendingConfirmsByTask[currentChatId.value || '']
        clearPendingQuestion(currentChatId.value || '')
        showConfirmDialog.value = false
        finalizeTurn({ cancel: true })
        isPaused.value = false
      }
      break
    case 'task_paused':
      isPaused.value = true
      break
    case 'task_resumed':
      isPaused.value = false
      break
    case 'error': {
      clearQueueNotice()
      delete pendingConfirmsByTask[currentChatId.value || '']
      clearPendingQuestion(currentChatId.value || '')
      // 失败落地：先把过程性的"重试中"横幅清掉，只留最后这张失败卡片
      for (const m of [...chatStore.messages]) {
        if (m.transient) chatStore.removeMessage(m.id)
      }
      // 找到最后一条空的 assistant 消息，更新为错误信息
      const lastAssistant = [...chatStore.messages].reverse().find(m => m.role === 'assistant' && !m.content)
      if (lastAssistant) {
        chatStore.updateMessage(lastAssistant.id, {
          content: data.message,
          status: 'error',
        })
      } else {
        // 没有空占位（例如工具调用后失败）也要用正式错误卡片，而不是普通系统文字，
        // 这样终态快照校准时还能识别成本地错误并保留下来。
        chatStore.addMessage({
          role: 'assistant',
          content: data.message || '任务执行失败',
          status: 'error',
        })
      }
      chatStore.setStreaming(false)
      finalizeTurn()
      break
    }
  }
}

function handleSend() {
  const text = chatStore.inputText.trim()
  const answerTarget = composerAnswerTarget.value
  if (answerTarget && text) {
    // 正在等选项时，底部输入框的内容直接作为自定义回答发回模型
    if (handleQuestionAnswer(answerTarget, { selected: [], custom: text })) {
      chatStore.inputText = ''
      nextTick(() => resetInputHeight())
    }
    return
  }
  if ((!text && !pendingImages.value.length) || chatStore.isStreaming) return
  handleSendWithContent(text)
  nextTick(() => resetInputHeight())
}

// 中文输入法：拼音选词时按回车不能当作"发送"
function handleEnterKey(e: KeyboardEvent) {
  if (e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  handleSend()
}

function handlePauseResume() {
  if (!chatStore.isStreaming) return
  const taskId = currentChatId.value
  if (!taskId) return
  if (isPaused.value) {
    // 继续
    ws?.send(JSON.stringify({ type: 'resume', task_id: taskId }))
    isPaused.value = false
  } else {
    // 暂停
    ws?.send(JSON.stringify({ type: 'pause', task_id: taskId }))
    isPaused.value = true
  }
}

function handleCancel() {
  if (!chatStore.isStreaming) return
  const taskId = currentChatId.value
  // 只取消当前对话的任务，其他对话继续在后台跑
  ws?.send(JSON.stringify({ type: 'cancel', task_id: taskId || undefined }))
  isPaused.value = false
  clearQueueNotice()
  if (taskId) delete pendingConfirmsByTask[taskId]
  if (taskId) clearPendingQuestion(taskId)
  showConfirmDialog.value = false
  // 和正常结束/失败走同一套收尾：停掉流式气泡和运行中的工具卡片。
  // 之前这里只把最后一条 assistant 标成 done、却把整轮标成非流式，导致
  // 工具卡片前面的旁白被误判成最终回答，5 个操作按钮跑到工具卡片上方。
  finalizeTurn({ cancel: true })
}


function retryLastMessage() {
  // 找到最后一条用户消息
  const msgs = chatStore.messages
  let lastUserMsg = ''
  for (let i = msgs.length - 1; i >= 0; i--) {
    if (msgs[i].role === 'user') {
      lastUserMsg = msgs[i].content
      break
    }
  }
  if (!lastUserMsg) return
  // 删掉最后一条错误消息
  const last = msgs[msgs.length - 1]
  if (last && last.status === 'error') {
    chatStore.messages.pop()
  }
  handleSendWithContent(lastUserMsg)
}

function goProjects() {
  router.push('/projects')
}

const RATING_KEY = 'pomeloz-ratings'
function msgKey(m: ChatMessage): string {
  return `${m.role}:${(m.content || '').slice(0, 60)}`
}
function loadRatings(): Record<string, string> {
  try { return JSON.parse(localStorage.getItem(RATING_KEY) || '{}') } catch { return {} }
}
function rateMessage(msg: ChatMessage, rating: 'up' | 'down') {
  // 以前只改内存里的字段，刷新即丢；现在落到 localStorage
  msg.rating = msg.rating === rating ? undefined : rating
  try {
    const map = loadRatings()
    const key = msgKey(msg)
    if (msg.rating) map[key] = msg.rating
    else delete map[key]
    localStorage.setItem(RATING_KEY, JSON.stringify(map))
  } catch {}
}

function goSettings() {
  router.push('/settings')
}

function goDownload() {
  router.push('/download')
}

function applySavedRatings() {
  const map = loadRatings()
  for (const m of chatStore.messages) {
    const k = msgKey(m)
    if (map[k]) m.rating = map[k] as ChatMessage['rating']
  }
}

function handleSwitchProject(projectId: string) {
  if (projectId === projectStore.currentProjectId) {
    showProjectSelector.value = false
    return
  }
  // 切换项目
  projectStore.switchProject(projectId)
  showProjectSelector.value = false
  currentChatTitle.value = ''
  clearActiveChatProject()
  // 清空当前对话
  chatStore.clearMessages()
  chatStore.setStreaming(false)
  isPaused.value = false
  // 可以在这里加载该项目的对话历史
}

// 组件卸载标志和定时器
let componentUnmounted = false
let reconnectTimer: ReturnType<typeof setTimeout> | null = null
let reconnectAttempts = 0  // 重连退避计数

onMounted(async () => {
  // 有没有事在等我（别的会话的审批），入口上要看得见
  refreshPendingApprovals()
  // 刷新页面后恢复的对话：把顶部标题补成后端保存的历史标题
  void refreshCurrentChatTitle()
  setInterval(refreshPendingApprovals, 15000)
  refreshSessionRules()
  // 前端有没有出新构建（页面常驻不刷新时用）
  void checkFrontendBuild()
  buildTimer = window.setInterval(checkFrontendBuild, 60000)
  document.addEventListener('visibilitychange', onVisibilityForBuild)
  document.addEventListener('visibilitychange', onVisibilityForChat)
  window.addEventListener('online', onVisibilityForChat)
  wsLivenessTimer = window.setInterval(checkWsLiveness, 10000)
  // 键盘刚弹出时滚到最新消息（换算在 App.vue 里全局做）
  window.addEventListener(KB_EVENT, onKeyboardChange)
  // 输入框变高/变矮时把真实高度写进变量，"回到底部"按钮才不会压住输入区
  if (inputFooterRef.value && 'ResizeObserver' in window) {
    footerRO = new ResizeObserver(() => {
      // 用 border-box 高度（contentRect 不含上下 padding，会让底部渐隐/回底按钮少算十几像素）
      const h = inputFooterRef.value?.getBoundingClientRect().height || 0
      if (h) document.documentElement.style.setProperty('--pomeloz-input-h', Math.round(h) + 'px')
    })
    footerRO.observe(inputFooterRef.value)
  }
  const savedFont = localStorage.getItem('pomeloz-font')
  if (savedFont) document.documentElement.style.fontSize = savedFont + 'px'
  settingsStore.loadSettings()
  void settingsStore.syncProvidersFromBackend()
  void settingsStore.syncSafetyFromBackend()
  void projectStore.loadProjects().then(() => syncRestoredChatProject()).catch(() => {})
  applySavedRatings()
  connectWebSocket()
  // 加载历史后滚到底部
  await nextTick()
  setTimeout(() => scrollToBottom(true), 300)
  // 页面加载后渲染历史图表
  setTimeout(async () => {
    if (messagesContainer.value) {
      await renderMermaid(messagesContainer.value)
      await renderECharts(messagesContainer.value)
    }
  }, 500)
  // 快捷键
  const onKeydown = (e: KeyboardEvent) => {
    if (e.key === 'Escape' && chatStore.isStreaming) {
      handleCancel()
    }
  }
  document.addEventListener('keydown', onKeydown)
  // 点击外部关闭项目选择器
  document.addEventListener('click', handleDocumentClick)

  // 代码块"运行"按钮 + 表格工具栏 事件委托
  const msgsEl = messagesContainer.value
  if (msgsEl) {
    msgsEl.addEventListener('click', (e: Event) => {
      // 代码块复制
      const copyCodeBtn = (e.target as HTMLElement).closest('[data-action="copy-code"]')
      if (copyCodeBtn) {
        const code = decodeURIComponent(copyCodeBtn.getAttribute('data-code') || '')
          || copyCodeBtn.closest('.code-wrapper')?.querySelector('code')?.textContent || ''
        copyText(code).then(ok => { if (ok) showCopyToast('已复制') })
        return
      }
      // 代码块下载
      const dlCodeBtn = (e.target as HTMLElement).closest('[data-action="download-code"]')
      if (dlCodeBtn) {
        const code = decodeURIComponent(dlCodeBtn.getAttribute('data-code') || '')
        const lang = dlCodeBtn.getAttribute('data-lang') || 'txt'
        const extMap: Record<string, string> = {
          python: 'py', shell: 'sh', bash: 'sh', sh: 'sh', js: 'js', javascript: 'js',
          json: 'json', html: 'html', css: 'css', vue: 'vue', ts: 'ts', typescript: 'ts',
          markdown: 'md', md: 'md', text: 'txt', plaintext: 'txt', svg: 'svg',
        }
        const blob = new Blob([code], { type: 'text/plain;charset=utf-8' })
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = `code.${extMap[lang] || 'txt'}`
        a.click()
        URL.revokeObjectURL(url)
        return
      }
      // 代码块展开
      const expandBtn = (e.target as HTMLElement).closest('[data-action="expand-code"]')
      if (expandBtn) {
        const pre = expandBtn.closest('.code-wrapper')?.querySelector('.code-block')
        if (pre) pre.classList.remove('code-block--folded')
        expandBtn.remove()
        return
      }
      // 运行代码按钮
      const runBtn = (e.target as HTMLElement).closest<HTMLElement>('.run-btn')
      if (runBtn) {
        const code = decodeURIComponent(runBtn.dataset.code || '')
        const lang = runBtn.dataset.lang || 'python'
        if (!code) return
        const prefix = ['shell','bash','sh'].includes(lang) ? '执行命令：' : '运行这段代码：'
        handleSendWithContent(prefix + '\n```' + lang + '\n' + code + '\n```')
        return
      }
      // 表格复制按钮
      const copyBtn = (e.target as HTMLElement).closest('[data-action="copy-table"]')
      if (copyBtn) {
        const wrapper = copyBtn.closest('.table-wrapper')
        const table = wrapper?.querySelector('table')
        if (table) {
          copyText(table.innerText).then((ok) => {
            if (ok) {
              copyBtn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>'
              setTimeout(() => { copyBtn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>' }, 1500)
            }
          })
        }
        return
      }
      // 表格导出 CSV
      const csvBtn = (e.target as HTMLElement).closest('[data-action="export-csv"]')
      if (csvBtn) {
        const wrapper = csvBtn.closest('.table-wrapper')
        const table = wrapper?.querySelector('table')
        if (table) {
          const rows = Array.from(table.querySelectorAll('tr'))
          const csv = rows.map(row => 
            Array.from(row.querySelectorAll('th,td'))
              .map(cell => `"${(cell as HTMLElement).innerText.replace(/"/g, '""')}"`)
              .join(',')
          ).join('\n')
          const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a')
          a.href = url
          a.download = `table-${Date.now()}.csv`
          a.click()
          URL.revokeObjectURL(url)
        }
        return
      }
    })
  }
})

onUnmounted(() => {
  componentUnmounted = true
  // 清理重连定时器
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  // 关闭 WebSocket 连接
  if (ws) {
    try { ws.close() } catch {}
    ws = null
  }
  // 移除事件监听器
  document.removeEventListener('click', handleDocumentClick)
  if (buildTimer) { clearInterval(buildTimer); buildTimer = 0 }
  document.removeEventListener('visibilitychange', onVisibilityForBuild)
  document.removeEventListener('visibilitychange', onVisibilityForChat)
  window.removeEventListener('online', onVisibilityForChat)
  if (wsLivenessTimer) { clearInterval(wsLivenessTimer); wsLivenessTimer = null }
  for (const t of sendReconcileTimers) clearTimeout(t)
  sendReconcileTimers.clear()
  window.removeEventListener(KB_EVENT, onKeyboardChange)
  footerRO?.disconnect()
})

function handleDocumentClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  // 如果点击的不是项目选择器相关元素，关闭它（选择项目已挪到输入区权限胶囊右边）
  if (!target.closest('.project-picker') && !target.closest('.project-selector')) {
    showProjectSelector.value = false
  }
  // 点面板和输入框以外的地方收起（点输入框会走 onTextareaFocus 收起）
  if (!target.closest('.composer')) {
    composerExpanded.value = false
  }
  if (!target.closest('.safety-picker')) {
    showSafetyMenu.value = false
  }
  if (!target.closest('.header-menu') && !target.closest('.chat-header__icon-btn')) {
    showHeaderMenu.value = false
  }
}
</script>

<style scoped src="./ChatView.css"></style>
