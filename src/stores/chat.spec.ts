import { describe, it, expect, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useChatStore } from '@/stores/chat'

describe('chat store 历史分页', () => {
  beforeEach(() => {
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('打开对话时记录后端分页位置（不再假装有全部历史）', () => {
    const store = useChatStore()
    store.loadMessagesForChat('t1', [
      { id: 'm1', role: 'user', content: 'hi', timestamp: 1 },
    ], { start: 40, total: 41, hasMore: true })
    expect(store.historyStart).toBe(40)
    expect(store.historyTotal).toBe(41)
    expect(store.hasMoreHistory).toBe(true)
  })

  it('加载更早一页时插到最前面并更新游标', () => {
    const store = useChatStore()
    store.loadMessagesForChat('t1', [
      { id: 'm3', role: 'assistant', content: 'c', timestamp: 3 },
    ], { start: 2, total: 3, hasMore: true })

    store.prependEarlier(
      [
        { id: 'm1', role: 'user', content: 'a', timestamp: 1 },
        { id: 'm2', role: 'assistant', content: 'b', timestamp: 2 },
      ],
      { start: 0, hasMore: false },
    )

    expect(store.messages.map(m => m.id)).toEqual(['m1', 'm2', 'm3'])
    expect(store.historyStart).toBe(0)
    expect(store.hasMoreHistory).toBe(false)
  })
})
