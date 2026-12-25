<template>
  <div class="question-card" :class="{ 'is-answered': isDone, 'is-expired': question.expired }">
    <div v-if="question.header" class="question-card__header">{{ question.header }}</div>
    <div class="question-card__title">{{ question.question }}</div>

    <div class="question-options">
      <button
        v-for="opt in question.options"
        :key="opt.label"
        type="button"
        class="question-option"
        :class="{
          'is-picked': isPicked(opt.label),
          'is-multi': question.multiSelect,
        }"
        :disabled="isDone"
        @click="handleOption(opt.label)"
      >
        <span class="question-option__mark" aria-hidden="true">
          {{ isPicked(opt.label) ? '✓' : '' }}
        </span>
        <span class="question-option__body">
          <span class="question-option__label">{{ opt.label }}</span>
          <span v-if="opt.description" class="question-option__desc">{{ opt.description }}</span>
        </span>
      </button>
    </div>

    <div v-if="question.allowCustom !== false" class="question-custom">
      <input
        v-model="customText"
        class="question-custom-input"
        type="text"
        :disabled="isDone"
        :placeholder="question.expired ? '已失效' : '自定义填写…'"
        maxlength="200"
        @keydown.enter.prevent="submitCustom"
      />
      <button
        type="button"
        class="question-custom-send"
        :disabled="isDone || !customText.trim()"
        @click="submitCustom"
      >
        发送
      </button>
    </div>

    <div v-if="!isDone" class="question-footer">
      <button
        type="button"
        class="question-skip"
        @click="skipQuestion"
      >
        跳过，让 AI 自己决定
      </button>
      <button
        v-if="question.multiSelect"
        type="button"
        class="question-confirm"
        :disabled="picked.length === 0 && !customText.trim()"
        @click="submitMulti"
      >
        确认选择<span v-if="picked.length">（{{ picked.length }}）</span>
      </button>
    </div>

    <div v-if="isDone || question.expired" class="question-result">
      <template v-if="question.expired && !hasAnswer">已失效</template>
      <template v-else>{{ resultLabel }}</template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { QuestionPayload } from '@/types/question'

const props = defineProps<{ question: QuestionPayload }>()
const emit = defineEmits<{
  (e: 'answer', payload: { selected: string[]; custom: string; skipped?: boolean }): void
}>()

const picked = ref<string[]>([])
const customText = ref('')

watch(
  () => [props.question.selected, props.question.custom, props.question.requestId],
  () => {
    picked.value = [...(props.question.selected || [])]
    customText.value = props.question.custom || ''
  },
  { immediate: true, deep: true },
)

const isDone = computed(() => !!props.question.answered || !!props.question.expired)
const hasAnswer = computed(() => {
  const q = props.question
  return !!q.skipped || !!(q.selected && q.selected.length) || !!(q.custom && q.custom.trim())
})
const resultLabel = computed(() => {
  const q = props.question
  if (q.skipped) return '已跳过，由 AI 自行决定'
  const pickedLabels = picked.value.length ? picked.value : (q.selected || [])
  const custom = (customText.value || q.custom || '').trim()
  if (pickedLabels.length && custom) return `已选择：${pickedLabels.join('、')}；自定义：${custom}`
  if (pickedLabels.length) return `已选择：${pickedLabels.join('、')}`
  if (custom) return `自定义回答：${custom}`
  return ''
})

function isPicked(label: string): boolean {
  return picked.value.includes(label)
}

function emitAnswer(selected: string[], custom: string, skipped = false) {
  emit('answer', { selected, custom, ...(skipped ? { skipped: true } : {}) })
}

function handleOption(label: string) {
  if (isDone.value) return
  if (props.question.multiSelect) {
    const idx = picked.value.indexOf(label)
    if (idx >= 0) picked.value.splice(idx, 1)
    else picked.value.push(label)
    return
  }
  // 单选：点一下立即发送，和元宝/豆包选项卡一样不用二次确认
  picked.value = [label]
  customText.value = ''
  emitAnswer([label], '')
}

function submitMulti() {
  if (isDone.value) return
  const custom = customText.value.trim()
  if (!picked.value.length && !custom) return
  emitAnswer([...picked.value], custom)
}

function submitCustom() {
  if (isDone.value) return
  const custom = customText.value.trim()
  if (!custom) return
  if (!props.question.multiSelect) picked.value = []
  emitAnswer(props.question.multiSelect ? [...picked.value] : [], custom)
}

function skipQuestion() {
  if (isDone.value) return
  picked.value = []
  customText.value = ''
  emitAnswer([], '', true)
}
</script>

<style scoped>
.question-card {
  width: 100%;
  max-width: 100%;
  padding: 14px 14px 12px;
  border-radius: var(--pomelo-radius-lg, 16px);
  border: 1px solid var(--pomelo-border, rgba(128, 128, 128, 0.22));
  background: var(--pomelo-surface-card, var(--pomelo-bg-elevated, #fff));
  box-shadow: var(--pomelo-shadow-sm, 0 2px 8px rgba(0, 0, 0, 0.05));
  box-sizing: border-box;
}
.question-card.is-expired {
  opacity: 0.72;
}
.question-card__header {
  display: inline-block;
  margin-bottom: 6px;
  padding: 2px 8px;
  border-radius: var(--pomelo-radius-full, 999px);
  background: var(--pomelo-primary-container, rgba(34, 197, 94, 0.12));
  color: var(--pomelo-primary, #16a34a);
  font-size: var(--pomelo-fs-xs, 12px);
  line-height: 1.5;
}
.question-card__title {
  margin-bottom: 10px;
  color: var(--pomelo-text, #1a2233);
  font-size: var(--pomelo-fs-base, 15px);
  font-weight: 600;
  line-height: 1.5;
  word-break: break-word;
}
.question-options {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.question-option {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  min-height: 44px;
  padding: 10px 12px;
  border-radius: var(--pomelo-radius-md, 12px);
  border: 1px solid var(--pomelo-border, rgba(128, 128, 128, 0.22));
  background: var(--pomelo-bg-soft, rgba(128, 128, 128, 0.06));
  color: var(--pomelo-text, #1a2233);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s, transform 0.1s;
  -webkit-tap-highlight-color: transparent;
}
.question-option:active:not(:disabled) {
  transform: scale(0.99);
}
.question-option:disabled {
  cursor: default;
}
.question-option.is-picked {
  border-color: var(--pomelo-primary, #16a34a);
  background: var(--pomelo-primary-container, rgba(34, 197, 94, 0.12));
}
.question-option__mark {
  flex: 0 0 18px;
  width: 18px;
  height: 18px;
  margin-top: 2px;
  border-radius: 50%;
  border: 1.5px solid var(--pomelo-outline, rgba(128, 128, 128, 0.45));
  color: var(--pomelo-on-primary, #fff);
  font-size: 12px;
  line-height: 18px;
  text-align: center;
  box-sizing: border-box;
}
.question-option.is-multi .question-option__mark {
  border-radius: 5px;
}
.question-option.is-picked .question-option__mark {
  border-color: var(--pomelo-primary, #16a34a);
  background: var(--pomelo-primary, #16a34a);
}
.question-option__body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.question-option__label {
  font-size: var(--pomelo-fs-base, 15px);
  line-height: 1.45;
  word-break: break-word;
}
.question-option__desc {
  color: var(--pomelo-text-secondary, #6b7280);
  font-size: var(--pomelo-fs-xs, 12px);
  line-height: 1.45;
  word-break: break-word;
}
.question-custom {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}
.question-custom-input {
  flex: 1;
  min-width: 0;
  height: 40px;
  padding: 0 12px;
  border-radius: var(--pomelo-radius-md, 12px);
  border: 1px solid var(--pomelo-border, rgba(128, 128, 128, 0.22));
  background: var(--pomelo-surface-lowest, var(--pomelo-bg, #fff));
  color: var(--pomelo-text, #1a2233);
  font-size: var(--pomelo-fs-sm, 14px);
  outline: none;
  box-sizing: border-box;
}
.question-custom-input:focus {
  border-color: var(--pomelo-primary, #16a34a);
}
.question-custom-input:disabled {
  opacity: 0.65;
}
.question-custom-send,
.question-confirm {
  flex: 0 0 auto;
  height: 40px;
  padding: 0 14px;
  border: none;
  border-radius: var(--pomelo-radius-md, 12px);
  background: var(--pomelo-primary, #16a34a);
  color: var(--pomelo-on-primary, #fff);
  font-size: var(--pomelo-fs-sm, 14px);
  font-weight: 600;
  cursor: pointer;
}
.question-custom-send:disabled,
.question-confirm:disabled {
  opacity: 0.45;
  cursor: default;
}
.question-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}
.question-skip {
  flex: 0 0 auto;
  min-height: 36px;
  padding: 0 10px;
  border: none;
  border-radius: var(--pomelo-radius-md, 12px);
  background: transparent;
  color: var(--pomelo-text-secondary, #6b7280);
  font-size: var(--pomelo-fs-xs, 12px);
  cursor: pointer;
  text-decoration: underline;
  text-underline-offset: 2px;
  -webkit-tap-highlight-color: transparent;
}
.question-skip:active {
  opacity: 0.65;
}
.question-confirm {
  flex: 1 1 auto;
  width: auto;
}
.question-result {
  margin-top: 10px;
  color: var(--pomelo-text-secondary, #6b7280);
  font-size: var(--pomelo-fs-xs, 12px);
  line-height: 1.5;
}
</style>