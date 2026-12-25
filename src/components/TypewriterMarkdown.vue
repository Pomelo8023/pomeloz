<template>
  <div class="typewriter-markdown markdown-body" v-html="renderedHtml"></div>
</template>

<script setup lang="ts">
import { computed, ref, watch, onUnmounted } from 'vue'
import { renderMarkdown } from '@/utils/markdown'

const props = defineProps<{
  text: string
  isStreaming?: boolean
  speed?: number
}>()

const displayText = ref('')
let currentIndex = 0
let animationTimer: ReturnType<typeof setTimeout> | null = null
let lastText = ''

const renderedHtml = computed(() => {
  return renderMarkdown(displayText.value)
})

function animate() {
  const target = props.text
  if (currentIndex < target.length) {
    // 每次显示 2-4 个字符，模拟自然打字速度
    const step = Math.min(4, target.length - currentIndex)
    currentIndex += step
    displayText.value = target.substring(0, currentIndex)
    animationTimer = setTimeout(animate, props.speed || 12)
  } else {
    displayText.value = target
    animationTimer = null
  }
}

watch(
  () => props.text,
  (newText) => {
    // 如果文本减少（比如重新生成），重置
    if (newText.length < lastText.length) {
      currentIndex = 0
      displayText.value = ''
    }
    lastText = newText

    // 如果没有正在进行的动画，启动新动画
    if (!animationTimer) {
      animate()
    }
  },
  { immediate: true }
)

onUnmounted(() => {
  if (animationTimer) {
    clearTimeout(animationTimer)
    animationTimer = null
  }
})
</script>

<style scoped>
.typewriter-markdown {
  display: inline;
}

/* 打字机光标效果 - 在 streaming 状态时显示 */
.typewriter-markdown::after {
  content: '';
  display: inline-block;
  width: 2px;
  height: 1em;
  background: var(--pomelo-primary, #8AAE3C);
  margin-left: 2px;
  vertical-align: text-bottom;
  animation: typewriter-blink 1s step-end infinite;
}

@keyframes typewriter-blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}
</style>
