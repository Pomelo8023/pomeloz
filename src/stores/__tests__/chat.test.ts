import { describe, it, expect, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useChatStore } from '@/stores/chat'

describe('useChatStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('should initialize with empty messages', () => {
    const store = useChatStore()
    expect(store.messages).toEqual([])
    expect(store.isStreaming).toBe(false)
    expect(store.isConnected).toBe(false)
  })

  it('should add a message', () => {
    const store = useChatStore()
    const msg = store.addMessage({ role: 'user', content: 'Hello' })
    expect(store.messages.length).toBe(1)
    expect(store.messages[0].content).toBe('Hello')
    expect(store.messages[0].role).toBe('user')
    expect(msg.id).toBeDefined()
  })

  it('should update a message', () => {
    const store = useChatStore()
    const msg = store.addMessage({ role: 'user', content: 'Hello' })
    store.updateMessage(msg.id, { content: 'Updated' })
    expect(store.messages[0].content).toBe('Updated')
  })

  it('should append to a message', () => {
    const store = useChatStore()
    const msg = store.addMessage({ role: 'assistant', content: 'Hello' })
    store.appendToMessage(msg.id, ' World')
    expect(store.messages[0].content).toBe('Hello World')
  })

  it('should clear messages', () => {
    const store = useChatStore()
    store.addMessage({ role: 'user', content: 'Hello' })
    store.addMessage({ role: 'assistant', content: 'Hi' })
    expect(store.messages.length).toBe(2)
    store.clearMessages()
    expect(store.messages.length).toBe(0)
  })

  it('should set connected state', () => {
    const store = useChatStore()
    store.setConnected(true)
    expect(store.isConnected).toBe(true)
    store.setConnected(false)
    expect(store.isConnected).toBe(false)
  })

  it('should set streaming state', () => {
    const store = useChatStore()
    store.setStreaming(true)
    expect(store.isStreaming).toBe(true)
    store.setStreaming(false)
    expect(store.isStreaming).toBe(false)
  })

  it('should start assistant stream', () => {
    const store = useChatStore()
    store.startAssistantStream()
    expect(store.messages.length).toBe(1)
    expect(store.messages[0].role).toBe('assistant')
    expect(store.messages[0].status).toBe('streaming')
    expect(store.isStreaming).toBe(true)
  })

  it('should not create duplicate streaming message', () => {
    const store = useChatStore()
    store.startAssistantStream()
    store.startAssistantStream()
    expect(store.messages.length).toBe(1)
  })

  it('should append assistant chunk', () => {
    const store = useChatStore()
    store.startAssistantStream()
    store.appendAssistantChunk('Hello')
    store.appendAssistantChunk(' World')
    expect(store.messages[0].content).toBe('Hello World')
  })

  it('should end assistant stream', () => {
    const store = useChatStore()
    store.startAssistantStream()
    store.appendAssistantChunk('Hello')
    store.endAssistantStream()
    expect(store.messages[0].status).toBe('done')
    expect(store.isStreaming).toBe(false)
  })

  it('should set input text', () => {
    const store = useChatStore()
    store.inputText = 'Hello'
    expect(store.inputText).toBe('Hello')
  })

  it('should set current chat id', () => {
    const store = useChatStore()
    store.currentChatId = 'chat-123'
    expect(store.currentChatId).toBe('chat-123')
  })
})
