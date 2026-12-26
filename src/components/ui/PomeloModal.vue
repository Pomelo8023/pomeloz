<template>
  <Teleport to="body">
    <Transition name="pomelo-modal">
      <div v-if="visible" class="pomelo-modal__overlay" @click.self="handleOverlayClick">
        <div :class="['pomelo-modal', `pomelo-modal--${size}`]" role="dialog" aria-modal="true">
          <div class="pomelo-modal__header">
            <h3 class="pomelo-modal__title">
              <span v-if="icon" class="pomelo-modal__icon" v-html="icon"></span>
              {{ title }}
            </h3>
            <button v-if="closable" class="pomelo-modal__close" @click="handleClose">×</button>
          </div>
          <div class="pomelo-modal__body">
            <slot></slot>
          </div>
          <div v-if="$slots.footer" class="pomelo-modal__footer">
            <slot name="footer"></slot>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup lang="ts">
import { watch } from 'vue'

interface Props {
  visible: boolean
  title?: string
  size?: 'small' | 'medium' | 'large' | 'full'
  closable?: boolean
  closeOnOverlay?: boolean
  icon?: string
}

const props = withDefaults(defineProps<Props>(), {
  title: '',
  size: 'medium',
  closable: true,
  closeOnOverlay: true,
  icon: '',
})

const emit = defineEmits<{
  (e: 'update:visible', value: boolean): void
  (e: 'close'): void
}>()

const handleClose = () => {
  emit('update:visible', false)
  emit('close')
}

const handleOverlayClick = () => {
  if (props.closeOnOverlay) {
    handleClose()
  }
}

// 锁定body滚动
watch(() => props.visible, (newVal) => {
  if (newVal) {
    document.body.style.overflow = 'hidden'
  } else {
    document.body.style.overflow = ''
  }
})
</script>

<style scoped>
.pomelo-modal__overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: var(--pomelo-z-overlay);
  padding: 20px;
}

.pomelo-modal {
  background: var(--color-bg-card, #fff);
  border-radius: var(--pomelo-radius-lg);
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.2);
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  animation: pomelo-modal-enter 0.3s ease;
}

.pomelo-modal--small {
  width: 400px;
  max-width: 100%;
}
.pomelo-modal--medium {
  width: 600px;
  max-width: 100%;
}
.pomelo-modal--large {
  width: 900px;
  max-width: 100%;
}
.pomelo-modal--full {
  width: 95vw;
  height: 90vh;
}

.pomelo-modal__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 24px;
  border-bottom: 1px solid #F0F4F8;
}

.pomelo-modal__title {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: #2D3748;
}

.pomelo-modal__icon :deep(svg) {
  width: 22px;
  height: 22px;
  color: var(--pomelo-primary-light);
}

.pomelo-modal__close {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--pomelo-radius-sm);
  background: transparent;
  color: #A0AEC0;
  font-size: 24px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}
.pomelo-modal__close:hover {
  background: #F0F4F8;
  color: #4A5568;
}

.pomelo-modal__body {
  padding: 24px;
  overflow-y: auto;
  flex: 1;
}

.pomelo-modal__footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  padding: 16px 24px;
  border-top: 1px solid #F0F4F8;
  background: #FAFCF5;
}

/* 动画 */
.pomelo-modal-enter-active,
.pomelo-modal-leave-active {
  transition: opacity 0.3s ease;
}
.pomelo-modal-enter-from,
.pomelo-modal-leave-to {
  opacity: 0;
}
.pomelo-modal-enter-active .pomelo-modal,
.pomelo-modal-leave-active .pomelo-modal {
  transition: transform 0.3s ease;
}
.pomelo-modal-enter-from .pomelo-modal,
.pomelo-modal-leave-to .pomelo-modal {
  transform: scale(0.95) translateY(20px);
}

@keyframes pomelo-modal-enter {
  from {
    opacity: 0;
    transform: scale(0.95) translateY(20px);
  }
  to {
    opacity: 1;
    transform: scale(1) translateY(0);
  }
}

/* 深色模式 */
.dark .pomelo-modal {
  background: #2D3748;
}
.dark .pomelo-modal__header {
  border-bottom-color: #4A5568;
}
.dark .pomelo-modal__title {
  color: #E2E8F0;
}
.dark .pomelo-modal__close:hover {
  background: #4A5568;
  color: #E2E8F0;
}
.dark .pomelo-modal__footer {
  border-top-color: #4A5568;
  background: var(--pomelo-bg-soft);
}
</style>
