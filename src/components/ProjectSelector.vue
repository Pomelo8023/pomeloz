<template>
  <div v-if="visible" class="project-selector" @click.self="$emit('close')">
    <div class="project-selector__panel">
      <div class="project-selector__header">切换项目</div>
      <div class="project-selector__list">
        <div
          v-for="project in projects"
          :key="project.id"
          class="project-selector__item"
          :class="{ active: project.id === currentProjectId }"
          @click="$emit('select', project.id)"
        >
          <div class="project-selector__item-icon">
            <PomeloIcon name="folder" :size="18" />
          </div>
          <div class="project-selector__item-info">
            <div class="project-selector__item-name">{{ project.name }}</div>
            <div class="project-selector__item-path">{{ project.path }}</div>
          </div>
          <PomeloIcon v-if="project.id === currentProjectId" name="check" :size="18" />
        </div>
      </div>
      <div class="project-selector__footer">
        <button class="project-selector__add-btn" @click="$emit('manage')">
          <PomeloIcon name="plus" :size="16" />
          管理项目
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import PomeloIcon from '@/components/PomeloIcon.vue'

interface Project {
  id: string
  name: string
  path: string
}

defineProps<{
  visible: boolean
  projects: Project[]
  currentProjectId: string | null
}>()

defineEmits<{
  select: [projectId: string]
  close: []
  manage: []
}>()
</script>

<style scoped>
.project-selector {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: var(--pomelo-z-overlay);
  display: flex;
  justify-content: center;
  padding-top: 56px;
}

.project-selector__panel {
  width: 320px;
  max-height: 400px;
  background: var(--pomelo-surface-high);
  border: 1px solid var(--pomelo-border);
  border-radius: var(--pomelo-radius-lg);
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.2);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  animation: slideDown 0.2s ease;
}

@keyframes slideDown {
  from {
    opacity: 0;
    transform: translateY(-10px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.project-selector__header {
  padding: 14px 16px;
  font-size: var(--pomelo-fs-callout);
  font-weight: 600;
  color: var(--pomelo-text);
  border-bottom: 1px solid var(--pomelo-border);
}

.project-selector__list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
}

.project-selector__item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--pomelo-radius-md);
  cursor: pointer;
  transition: var(--pomelo-transition);
}

.project-selector__item:hover {
  background: var(--pomelo-surface-highest);
}

.project-selector__item.active {
  background: var(--pomelo-primary-container);
}

.project-selector__item-icon {
  font-size: 18px;
  flex-shrink: 0;
}

.project-selector__item-info {
  flex: 1;
  min-width: 0;
}

.project-selector__item-name {
  font-size: var(--pomelo-fs-callout);
  font-weight: 500;
  color: var(--pomelo-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.project-selector__item-path {
  font-size: 11px;
  color: var(--pomelo-text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  margin-top: 2px;
}

.project-selector__check {
  color: var(--pomelo-primary);
  flex-shrink: 0;
}

.project-selector__footer {
  padding: 10px 12px;
  border-top: 1px solid var(--pomelo-border);
}

.project-selector__add-btn {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 10px;
  background: transparent;
  border: 1px dashed var(--pomelo-border);
  border-radius: var(--pomelo-radius-md);
  font-size: var(--pomelo-fs-sm);
  color: var(--pomelo-text-secondary);
  cursor: pointer;
  transition: var(--pomelo-transition);
}

.project-selector__add-btn:hover {
  border-color: var(--pomelo-primary);
  color: var(--pomelo-primary);
  background: var(--pomelo-primary-container);
}
</style>
