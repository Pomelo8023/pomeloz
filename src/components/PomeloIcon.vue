<template>
  <!-- 统一图标：24 画布 + 随尺寸收细的描边，size 决定视觉粗细 -->
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    v-html="path"
  />
</template>

<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(defineProps<{ name: string; size?: number | string }>(), {
  size: 22,
})

// 小图标用细一点的描边，否则 14px 下糊成一坨
const strokeWidth = computed(() => {
  const s = Number(props.size)
  if (!s) return 2
  if (s <= 14) return 1.6
  if (s <= 18) return 1.75
  if (s <= 24) return 2
  return 2.1
})

const ICONS: Record<string, string> = {
    'panel-left': '<rect x="3" y="3" width="18" height="18" rx="2.5"/><path d="M9.5 3.5v17"/>',
    menu: '<path d="M4 7h16"/><path d="M4 12h16"/><path d="M4 17h16"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    folder: '<path d="M3 7.5A2.5 2.5 0 0 1 5.5 5h3.2c.6 0 1.2.24 1.6.7l1 1.2h7.2A2.5 2.5 0 0 1 21 9.4v7.1A2.5 2.5 0 0 1 18.5 19h-13A2.5 2.5 0 0 1 3 16.5z"/>',
    download: '<path d="M12 3.5v11"/><path d="M7.5 10.5 12 15l4.5-4.5"/><path d="M4.5 17.5v1A2.5 2.5 0 0 0 7 21h10a2.5 2.5 0 0 0 2.5-2.5v-1"/>',
    'chat-new': '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22z"/><path d="M8 12h8"/><path d="M12 8v8"/>',
    trash: '<path d="M4 7h16"/><path d="M9.5 7V4.8A.8.8 0 0 1 10.3 4h3.4a.8.8 0 0 1 .8.8V7"/><path d="M6.5 7l.8 12a2 2 0 0 0 2 1.9h5.4a2 2 0 0 0 2-1.9L18.5 7"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
    check: '<path d="M20 6.5 9.5 17 4 11.5"/>',
    'chevron-down': '<path d="M6 9.5 12 15.5 18 9.5"/>',
    'chevron-right': '<path d="M9.5 6 15.5 12 9.5 18"/>',
    'chevron-left': '<path d="M14.5 6 8.5 12l6 6"/>',
    grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.6"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.6"/>',
    'more-v': '<circle cx="12" cy="5.5" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="12" cy="18.5" r="1.3"/>',
    'more-h': '<circle cx="5.5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="18.5" cy="12" r="1.3"/>',
    pencil: '<path d="M16.8 3.4a2.6 2.6 0 0 1 3.7 3.7L8 19.6 3.5 21l1.4-4.5z"/><path d="M14.2 6 18 9.8"/>',
    alert: '<circle cx="12" cy="12" r="8.6"/><path d="M12 7.6v5"/><path d="M12 16.2h.01"/>',
    x: '<path d="M18 6 6 18"/><path d="M6 6l12 12"/>',
    plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
    copy: '<rect x="9" y="9" width="11.5" height="11.5" rx="2.5"/><path d="M15 6.5V5.5A2.5 2.5 0 0 0 12.5 3h-7A2.5 2.5 0 0 0 3 5.5v7A2.5 2.5 0 0 0 5.5 15H6.5"/>',
    refresh: '<path d="M20 12a8 8 0 1 1-2.6-5.9"/><path d="M20 4v4.5h-4.5"/>',
    'thumb-up': '<path d="M7 21V10.5l4-7A1.6 1.6 0 0 1 13.4 4c.9.3 1.3 1.2 1.1 2.1L13.8 9h4.7a2.2 2.2 0 0 1 2.2 2.6l-1.3 7A2.6 2.6 0 0 1 16.8 21z"/><path d="M7 10.5H4.8A1.8 1.8 0 0 0 3 12.3v6.9A1.8 1.8 0 0 0 4.8 21H7"/>',
    'thumb-down': '<path d="M17 3v10.5l-4 7A1.6 1.6 0 0 1 10.6 20c-.9-.3-1.3-1.2-1.1-2.1L10.2 15H5.5a2.2 2.2 0 0 1-2.2-2.6l1.3-7A2.6 2.6 0 0 1 7.2 3z"/><path d="M17 13.5h2.2A1.8 1.8 0 0 0 21 11.7V4.8A1.8 1.8 0 0 0 19.2 3H17"/>',
    clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3.2 2"/>',
    image: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><circle cx="8.5" cy="9.8" r="1.6"/><path d="M20.5 16 16 11.5a1.6 1.6 0 0 0-2.3 0L5 20"/>',
    mic: '<rect x="9" y="3" width="6" height="10.5" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0"/><path d="M12 18v3"/>',
    camera: '<path d="M3.5 8.5A2 2 0 0 1 5.5 6.5h2l1.2-1.8a1 1 0 0 1 .8-.45h5a1 1 0 0 1 .8.45L16.5 6.5h2a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/><circle cx="12" cy="12.5" r="3.2"/>',
    voice: '<path d="M4 10v4"/><path d="M8 7v10"/><path d="M12 4v16"/><path d="M16 7v10"/><path d="M20 10v4"/>',
    send: '<path d="M12 19.5V5"/><path d="M5.5 11.5 12 5l6.5 6.5"/>',
    stop: '<rect x="6.5" y="6.5" width="11" height="11" rx="2.5"/>',
    pause: '<path d="M9.5 5v14"/><path d="M14.5 5v14"/>',
    play: '<path d="M8 5.5 18.5 12 8 18.5z"/>',
    file: '<path d="M13.5 3H7.5A2.5 2.5 0 0 0 5 5.5v13A2.5 2.5 0 0 0 7.5 21h9a2.5 2.5 0 0 0 2.5-2.5V8.5z"/><path d="M13.5 3v5.5H19"/>',
    logo: '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 16.5V8h3.8a2.6 2.6 0 0 1 0 5.2H8.5"/>',
}

const path = computed(() => ICONS[props.name] || '')
</script>
