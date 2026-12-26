/**
 * 主题色（Accent）元数据。
 * 真正的颜色令牌定义在 App.vue 的 CSS 变量里（:root[data-accent="..."] / .light[data-accent="..."]），
 * 这里只放给设置页色板和持久化校验用的轻量信息。
 * 默认：柚子绿（green）——还原最初的主题色。
 */
export type AccentId = 'green' | 'orange' | 'blue' | 'purple' | 'gray'

export interface AccentOption {
  id: AccentId
  label: string
  /** 设置页色板小圆点用的代表色（深色主题下的主色） */
  color: string
  desc: string
}

export const ACCENTS: AccentOption[] = [
  { id: 'green', label: '柚子绿', color: '#7A9E2E', desc: '最初的清爽主题色' },
  { id: 'orange', label: '暖阳橙', color: '#F26B2A', desc: 'v0.2.6 暖色主题' },
  { id: 'blue', label: '海湾蓝', color: '#4E9CF5', desc: '冷静通透' },
  { id: 'purple', label: '葡萄紫', color: '#A78BFA', desc: '柔和梦幻' },
  { id: 'gray', label: '石墨灰', color: '#A9B4C4', desc: '低调中性' },
]

export const DEFAULT_ACCENT: AccentId = 'green'

export function normalizeAccent(value: unknown): AccentId {
  return ACCENTS.some((a) => a.id === value) ? (value as AccentId) : DEFAULT_ACCENT
}

export function accentLabel(id: AccentId): string {
  return ACCENTS.find((a) => a.id === id)?.label ?? '柚子绿'
}