<template>
  <nav class="m-tabbar" role="navigation" aria-label="主导航">
    <router-link
      v-for="t in tabs"
      :key="t.to"
      :to="t.to"
      class="m-tabbar__item"
      :class="{ 'is-active': isActive(t.to) }"
      :aria-current="isActive(t.to) ? 'page' : undefined"
    >
      <span class="m-tabbar__icon">
        <PomeloIcon :name="t.icon" :size="21" />
      </span>
      <span class="m-tabbar__label">{{ t.label }}</span>
    </router-link>
  </nav>
</template>

<script setup lang="ts">
// 移动端底部导航：桌面端（>768px）整体隐藏，不影响桌面布局
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import PomeloIcon from './PomeloIcon.vue'

const route = useRoute()

const tabs = [
  { to: '/', label: '对话', icon: 'chat-new' },
  { to: '/projects', label: '项目', icon: 'folder' },
  { to: '/download', label: '下载', icon: 'download' },
  { to: '/settings', label: '设置', icon: 'settings' },
] as const

const currentPath = computed(() => route.path || '/')
function isActive(to: string) {
  return to === '/' ? currentPath.value === '/' : currentPath.value.startsWith(to)
}
</script>

<style scoped>
.m-tabbar {
  display: none;
}

@media (max-width: 768px) {
  .m-tabbar {
    position: fixed;
    left: 12px;
    right: 12px;
    bottom: calc(8px + var(--pomeloz-inset-bottom, env(safe-area-inset-bottom, 0px)));
    z-index: 60;
    display: flex;
    align-items: center;
    justify-content: space-around;
    height: 56px;
    padding: 0 6px;
    border-radius: 24px;
    background: var(--pomelo-glass-bg-strong);
    -webkit-backdrop-filter: blur(22px) saturate(180%);
    backdrop-filter: blur(22px) saturate(180%);
    border: 1px solid var(--pomelo-glass-border);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.28), var(--pomelo-highlight-inset);
    box-sizing: border-box;
    -webkit-tap-highlight-color: transparent;
  }

  .m-tabbar__item {
    flex: 1;
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 2px;
    color: var(--pomelo-text-tertiary);
    text-decoration: none;
    font-size: 10.5px;
    font-weight: 500;
    letter-spacing: 0.2px;
    transition: color 0.18s ease;
  }

  .m-tabbar__icon {
    width: 44px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 12px;
    transition: background 0.18s ease, color 0.18s ease, transform 0.18s ease;
  }

  .m-tabbar__item.is-active {
    color: var(--pomelo-primary-light);
  }

  .m-tabbar__item.is-active .m-tabbar__icon {
    background: var(--pomelo-primary-container);
    color: var(--pomelo-primary-light);
  }

  .m-tabbar__item:active .m-tabbar__icon {
    transform: scale(0.92);
  }
}

/* 键盘弹起时收起，避免悬浮在键盘/输入框上方挡视线 */
:global(body.kb-open) .m-tabbar {
  display: none;
}
</style>