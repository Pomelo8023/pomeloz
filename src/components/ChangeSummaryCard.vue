<template>
  <div class="change-card" :class="{ 'is-changed': summary.changed, 'is-open': expanded }">
    <button
      type="button"
      class="change-card__head"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="change-card__icon" aria-hidden="true">
        <svg v-if="summary.changed" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 20h9" />
          <path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z" />
        </svg>
        <svg v-else width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M9 15l2 2 4-4" />
        </svg>
      </span>
      <span class="change-card__label">
        <template v-if="summary.changed">修改了 {{ files.length }} 个文件</template>
        <template v-else>未修改文件</template>
      </span>
      <span v-if="summary.changed" class="change-card__stats">
        <span class="is-plus">+{{ totalAdded }}</span>
        <span class="is-minus">-{{ totalRemoved }}</span>
      </span>
      <span v-else class="change-card__muted">本次任务没有改文件</span>
      <svg
        class="change-card__chevron"
        width="14"
        height="14"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <polyline points="6 9 12 15 18 9" />
      </svg>
    </button>

    <div v-if="expanded" class="change-card__body">
      <p v-if="!summary.changed" class="change-card__empty">
        本次只做了查看或回答，没有创建、修改或删除任何文件。
      </p>
      <template v-else>
        <ul class="change-card__files">
          <li v-for="f in files" :key="f.path" class="change-card__file">
            <span class="change-card__path" :title="f.path">{{ f.path }}</span>
            <span v-if="!f.existed" class="change-card__tag">新建</span>
            <span class="change-card__diff">
              <span class="is-plus">+{{ f.added }}</span>
              <span class="is-minus">-{{ f.removed }}</span>
            </span>
          </li>
        </ul>
        <p v-if="summary.blocked?.length" class="change-card__blocked">
          被锁定的文件：{{ summary.blocked.join('、') }}
        </p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import type { EditSummary } from '@/utils/changeRecord'

const props = defineProps<{ summary: EditSummary }>()
const expanded = ref(false)

/** 同一个文件改多次合并成一行，+/- 累加 */
const files = computed(() => {
  const map = new Map<string, { path: string; added: number; removed: number; existed: boolean }>()
  for (const f of props.summary.files || []) {
    const key = f.path
    const cur = map.get(key)
    if (cur) {
      cur.added += f.added || 0
      cur.removed += f.removed || 0
      if (f.existed === false) cur.existed = false
    } else {
      map.set(key, {
        path: f.path,
        added: f.added || 0,
        removed: f.removed || 0,
        existed: f.existed !== false,
      })
    }
  }
  return Array.from(map.values())
})

const totalAdded = computed(() => files.value.reduce((s, f) => s + f.added, 0))
const totalRemoved = computed(() => files.value.reduce((s, f) => s + f.removed, 0))
</script>

<style scoped>
.change-card {
  margin-top: 10px;
  border: 1px solid var(--pomelo-border, rgba(255, 255, 255, 0.1));
  border-radius: 10px;
  background: var(--pomelo-surface-high, rgba(255, 255, 255, 0.04));
  overflow: hidden;
  font-size: 12.5px;
  line-height: 1.4;
  color: var(--pomelo-text-secondary);
}
.change-card.is-changed {
  border-color: color-mix(in srgb, var(--pomelo-primary, #8ab4f8) 38%, transparent);
}
.change-card__head {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 8px 10px;
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  cursor: pointer;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
}
.change-card__head:active {
  background: rgba(255, 255, 255, 0.05);
}
.change-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.07);
  color: var(--pomelo-text-secondary);
}
.change-card.is-changed .change-card__icon {
  background: color-mix(in srgb, var(--pomelo-primary, #8ab4f8) 18%, transparent);
  color: var(--pomelo-primary-light, var(--pomelo-primary, #8ab4f8));
}
.change-card__label {
  font-weight: 600;
  color: var(--pomelo-text);
  white-space: nowrap;
}
.change-card__muted {
  color: var(--pomelo-text-secondary);
  opacity: 0.75;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.change-card__stats,
.change-card__diff {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-variant-numeric: tabular-nums;
  font-size: 12px;
}
.change-card__stats {
  margin-left: 2px;
}
.is-plus {
  color: #3fcf8e;
}
.is-minus {
  color: #ff7b72;
}
.change-card__chevron {
  margin-left: auto;
  flex-shrink: 0;
  color: var(--pomelo-text-secondary);
  opacity: 0.8;
  transition: transform 0.18s ease;
}
.change-card.is-open .change-card__chevron {
  transform: rotate(180deg);
}
.change-card__body {
  padding: 2px 10px 10px;
  border-top: 1px solid var(--pomelo-border, rgba(255, 255, 255, 0.08));
}
.change-card__empty {
  margin: 8px 0 0;
  color: var(--pomelo-text-secondary);
}
.change-card__files {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.change-card__file {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.change-card__path {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--pomelo-text);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
}
.change-card__tag {
  flex-shrink: 0;
  padding: 1px 5px;
  border-radius: 5px;
  background: color-mix(in srgb, #3fcf8e 18%, transparent);
  color: #3fcf8e;
  font-size: 11px;
}
.change-card__blocked {
  margin: 8px 0 0;
  color: #ffb86b;
  font-size: 12px;
}
</style>