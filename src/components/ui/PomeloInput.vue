<template>
  <div :class="['pomelo-input-wrapper', { 'pomelo-input-wrapper--error': error }]">
    <label v-if="label" class="pomelo-input__label">{{ label }}</label>
    <div class="pomelo-input__container">
      <span v-if="prefixIcon" class="pomelo-input__prefix" v-html="prefixIcon"></span>
      <input
        v-if="type !== 'textarea'"
        ref="inputRef"
        :type="type"
        :value="modelValue"
        :placeholder="placeholder"
        :disabled="disabled"
        :readonly="readonly"
        :maxlength="maxlength"
        class="pomelo-input"
        @input="handleInput"
        @focus="handleFocus"
        @blur="handleBlur"
      />
      <textarea
        v-else
        ref="textareaRef"
        :value="modelValue"
        :placeholder="placeholder"
        :disabled="disabled"
        :readonly="readonly"
        :maxlength="maxlength"
        :rows="rows"
        class="pomelo-textarea"
        @input="handleInput"
        @focus="handleFocus"
        @blur="handleBlur"
      ></textarea>
      <span v-if="suffixIcon" class="pomelo-input__suffix" v-html="suffixIcon"></span>
      <button
        v-if="clearable && modelValue && !disabled"
        class="pomelo-input__clear"
        @click="handleClear"
      >
        ×
      </button>
    </div>
    <div v-if="error || hint" class="pomelo-input__message">
      <span v-if="error" class="pomelo-input__error">{{ error }}</span>
      <span v-else-if="hint" class="pomelo-input__hint">{{ hint }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'

interface Props {
  modelValue: string
  type?: 'text' | 'password' | 'email' | 'number' | 'textarea'
  label?: string
  placeholder?: string
  disabled?: boolean
  readonly?: boolean
  maxlength?: number
  rows?: number
  error?: string
  hint?: string
  prefixIcon?: string
  suffixIcon?: string
  clearable?: boolean
}

withDefaults(defineProps<Props>(), {
  type: 'text',
  label: '',
  placeholder: '',
  disabled: false,
  readonly: false,
  maxlength: undefined,
  rows: 3,
  error: '',
  hint: '',
  prefixIcon: '',
  suffixIcon: '',
  clearable: false,
})

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void
  (e: 'focus', event: FocusEvent): void
  (e: 'blur', event: FocusEvent): void
  (e: 'clear'): void
}>()

const inputRef = ref<HTMLInputElement>()
const textareaRef = ref<HTMLTextAreaElement>()

const handleInput = (event: Event) => {
  const target = event.target as HTMLInputElement | HTMLTextAreaElement
  emit('update:modelValue', target.value)
}

const handleFocus = (event: FocusEvent) => {
  emit('focus', event)
}

const handleBlur = (event: FocusEvent) => {
  emit('blur', event)
}

const handleClear = () => {
  emit('update:modelValue', '')
  emit('clear')
}

const focus = () => {
  inputRef.value?.focus()
  textareaRef.value?.focus()
}

defineExpose({ focus })
</script>

<style scoped>
.pomelo-input-wrapper {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pomelo-input__label {
  font-size: var(--pomelo-fs-sm);
  font-weight: 500;
  color: #4A5568;
}

.pomelo-input__container {
  position: relative;
  display: flex;
  align-items: center;
  border: 1px solid #E2E8F0;
  border-radius: var(--pomelo-radius-sm);
  background: var(--color-bg-card, #fff);
  transition: all 0.2s ease;
}

.pomelo-input__container:focus-within {
  border-color: var(--pomelo-primary);
  box-shadow: 0 0 0 3px var(--pomelo-primary-container);
}

.pomelo-input-wrapper--error .pomelo-input__container {
  border-color: #C25E1A;
}
.pomelo-input-wrapper--error .pomelo-input__container:focus-within {
  box-shadow: 0 0 0 3px rgba(194, 94, 26, 0.15);
}

.pomelo-input,
.pomelo-textarea {
  flex: 1;
  padding: 10px 12px;
  border: none;
  outline: none;
  background: transparent;
  font-size: var(--pomelo-fs-callout);
  color: #2D3748;
  font-family: inherit;
}

.pomelo-textarea {
  resize: vertical;
  min-height: 80px;
  line-height: 1.5;
}

.pomelo-input::placeholder,
.pomelo-textarea::placeholder {
  color: #A0AEC0;
}

.pomelo-input:disabled,
.pomelo-textarea:disabled {
  background: #F7FAFC;
  color: #A0AEC0;
  cursor: not-allowed;
}

.pomelo-input__prefix,
.pomelo-input__suffix {
  display: flex;
  align-items: center;
  padding: 0 8px;
  color: #A0AEC0;
}
.pomelo-input__prefix :deep(svg),
.pomelo-input__suffix :deep(svg) {
  width: 16px;
  height: 16px;
}

.pomelo-input__clear {
  position: absolute;
  right: 8px;
  width: 20px;
  height: 20px;
  border: none;
  border-radius: 50%;
  background: #E2E8F0;
  color: #718096;
  font-size: var(--pomelo-fs-callout);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s ease;
}
.pomelo-input__clear:hover {
  background: #CBD5E0;
  color: #4A5568;
}

.pomelo-input__message {
  font-size: var(--pomelo-fs-xs);
  min-height: 16px;
}

.pomelo-input__error {
  color: #C25E1A;
}

.pomelo-input__hint {
  color: #A0AEC0;
}

/* 深色模式 */
.dark .pomelo-input__label {
  color: #CBD5E0;
}
.dark .pomelo-input__container {
  background: #2D3748;
  border-color: #4A5568;
}
.dark .pomelo-input,
.dark .pomelo-textarea {
  color: #E2E8F0;
}
.dark .pomelo-input::placeholder,
.dark .pomelo-textarea::placeholder {
  color: #718096;
}
.dark .pomelo-input:disabled,
.dark .pomelo-textarea:disabled {
  background: #1A202C;
  color: #718096;
}
</style>
