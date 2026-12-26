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
/* 全部走 --pomelo-* 令牌，深浅色主题自动适配，不再写死绿色 */
.pomelo-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: none;
  border-radius: 12px;
  font-weight: 600;
  font-family: inherit;
  cursor: pointer;
  transition: transform 0.15s ease, filter 0.15s ease, background 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease, color 0.15s ease;
  outline: none;
  white-space: nowrap;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}

.pomelo-button:focus-visible {
  box-shadow: 0 0 0 3px var(--pomelo-primary-container);
}

/* 变体 */
.pomelo-button--primary {
  background: var(--pomelo-grad-primary);
  color: var(--pomelo-on-primary);
  box-shadow: var(--pomelo-shadow-primary);
}
.pomelo-button--primary:hover:not(:disabled) {
  filter: brightness(1.07);
  transform: translateY(-1px);
}
.pomelo-button--primary:active:not(:disabled) {
  transform: translateY(0) scale(0.98);
  filter: brightness(0.98);
}

.pomelo-button--secondary {
  background: var(--pomelo-bg-soft);
  color: var(--pomelo-text);
  border: 1px solid var(--pomelo-border);
}
.pomelo-button--secondary:hover:not(:disabled) {
  background: var(--pomelo-primary-container);
  border-color: color-mix(in srgb, var(--pomelo-primary) 55%, transparent);
  color: var(--pomelo-primary-light);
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
  background: linear-gradient(135deg, #FF6A5E 0%, #E5483B 100%);
  color: white;
  box-shadow: 0 4px 14px rgba(229, 72, 59, 0.3);
}
.pomelo-button--danger:hover:not(:disabled) {
  filter: brightness(1.06);
  transform: translateY(-1px);
}

.pomelo-button--ghost {
  background: transparent;
  color: var(--pomelo-text-secondary);
}
.pomelo-button--ghost:hover:not(:disabled) {
  background: var(--pomelo-bg-soft);
  color: var(--pomelo-primary-light);
}

.pomelo-button--text {
  background: transparent;
  color: var(--pomelo-primary-light);
  padding: 4px 8px;
}
.pomelo-button--text:hover:not(:disabled) {
  background: var(--pomelo-primary-container);
}

/* 尺寸 */
.pomelo-button--small {
  padding: 7px 14px;
  font-size: var(--pomelo-fs-sm);
  border-radius: 10px;
}
.pomelo-button--medium {
  padding: 9px 18px;
  font-size: var(--pomelo-fs-callout);
}
.pomelo-button--large {
  padding: 12px 24px;
  font-size: 16px;
  border-radius: 14px;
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
</style>