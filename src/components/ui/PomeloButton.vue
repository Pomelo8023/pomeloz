<template>
  <button
    :class="[
      'pomelo-button',
      `pomelo-button--${variant}`,
      `pomelo-button--${size}`,
      { 'pomelo-button--loading': loading },
      { 'pomelo-button--disabled': disabled },
      { 'pomelo-button--block': block },
    ]"
    :disabled="disabled || loading"
    @click="handleClick"
  >
    <span v-if="loading" class="pomelo-button__spinner"></span>
    <span v-if="icon && !loading" class="pomelo-button__icon" v-html="icon"></span>
    <span v-if="$slots.default" class="pomelo-button__text">
      <slot></slot>
    </span>
  </button>
</template>

<script setup lang="ts">
import {} from 'vue'

interface Props {
  variant?: 'primary' | 'secondary' | 'success' | 'warning' | 'danger' | 'ghost' | 'text'
  size?: 'small' | 'medium' | 'large'
  loading?: boolean
  disabled?: boolean
  block?: boolean
  icon?: string
  type?: 'button' | 'submit' | 'reset'
}

const props = withDefaults(defineProps<Props>(), {
  variant: 'primary',
  size: 'medium',
  loading: false,
  disabled: false,
  block: false,
  icon: '',
  type: 'button',
})

const emit = defineEmits<{
  (e: 'click', event: MouseEvent): void
}>()

const handleClick = (event: MouseEvent) => {
  if (props.disabled || props.loading) return
  emit('click', event)
}
</script>

<style scoped>
.pomelo-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: none;
  border-radius: var(--pomelo-radius-sm);
  font-weight: 500;
  cursor: pointer;
  transition: all 0.2s ease;
  outline: none;
  white-space: nowrap;
  user-select: none;
}

.pomelo-button:focus-visible {
  box-shadow: 0 0 0 3px rgba(138, 174, 60, 0.3);
}

/* 变体 */
.pomelo-button--primary {
  background: linear-gradient(135deg, #8AAE3C 0%, #7A9E2C 100%);
  color: white;
  box-shadow: 0 2px 8px rgba(138, 174, 60, 0.3);
}
.pomelo-button--primary:hover:not(:disabled) {
  background: linear-gradient(135deg, #9ABE4C 0%, #8AAE3C 100%);
  box-shadow: 0 4px 12px rgba(138, 174, 60, 0.4);
  transform: translateY(-1px);
}
.pomelo-button--primary:active:not(:disabled) {
  transform: translateY(0);
  box-shadow: 0 2px 4px rgba(138, 174, 60, 0.3);
}

.pomelo-button--secondary {
  background: #F5F8EE;
  color: #6B8A2E;
  border: 1px solid #D4E0B8;
}
.pomelo-button--secondary:hover:not(:disabled) {
  background: #E8F0D8;
  border-color: #8AAE3C;
}

.pomelo-button--success {
  background: linear-gradient(135deg, #52C41A 0%, #389E0D 100%);
  color: white;
}

.pomelo-button--warning {
  background: linear-gradient(135deg, #FAAD14 0%, #D48806 100%);
  color: white;
}

.pomelo-button--danger {
  background: linear-gradient(135deg, #C25E1A 0%, #A04E0A 100%);
  color: white;
  box-shadow: 0 2px 8px rgba(194, 94, 26, 0.3);
}
.pomelo-button--danger:hover:not(:disabled) {
  background: linear-gradient(135deg, #D26E2A 0%, #C25E1A 100%);
  box-shadow: 0 4px 12px rgba(194, 94, 26, 0.4);
}

.pomelo-button--ghost {
  background: transparent;
  color: #6B8A2E;
}
.pomelo-button--ghost:hover:not(:disabled) {
  background: #F5F8EE;
}

.pomelo-button--text {
  background: transparent;
  color: #6B8A2E;
  padding: 4px 8px;
}
.pomelo-button--text:hover:not(:disabled) {
  background: #F5F8EE;
  text-decoration: underline;
}

/* 尺寸 */
.pomelo-button--small {
  padding: 6px 12px;
  font-size: var(--pomelo-fs-xs);
  border-radius: var(--pomelo-radius-sm);
}
.pomelo-button--medium {
  padding: 8px 16px;
  font-size: var(--pomelo-fs-callout);
}
.pomelo-button--large {
  padding: 12px 24px;
  font-size: 16px;
  border-radius: var(--pomelo-radius-md);
}

/* 状态 */
.pomelo-button--loading {
  cursor: wait;
  opacity: 0.7;
}
.pomelo-button--disabled {
  cursor: not-allowed;
  opacity: 0.5;
}
.pomelo-button--block {
  display: flex;
  width: 100%;
}

/* 加载动画 */
.pomelo-button__spinner {
  width: 16px;
  height: 16px;
  border: 2px solid rgba(255, 255, 255, 0.3);
  border-top-color: white;
  border-radius: 50%;
  animation: pomelo-spin 0.8s linear infinite;
}

@keyframes pomelo-spin {
  to { transform: rotate(360deg); }
}

.pomelo-button__icon {
  display: inline-flex;
  align-items: center;
}
.pomelo-button__icon :deep(svg) {
  width: 1em;
  height: 1em;
}

/* 深色模式 */
.dark .pomelo-button--secondary {
  background: rgba(138, 174, 60, 0.1);
  color: #A8C858;
  border-color: rgba(138, 174, 60, 0.3);
}
.dark .pomelo-button--secondary:hover:not(:disabled) {
  background: rgba(138, 174, 60, 0.2);
}
.dark .pomelo-button--ghost,
.dark .pomelo-button--text {
  color: #A8C858;
}
.dark .pomelo-button--ghost:hover:not(:disabled),
.dark .pomelo-button--text:hover:not(:disabled) {
  background: rgba(138, 174, 60, 0.1);
}
</style>
