// 浏览器窗口扩展属性（替代到处写 window as any）
export interface MermaidInstance {
  initialize: (opts: Record<string, unknown>) => void
  render: (id: string, source: string) => Promise<{ svg?: string }>
}

export interface SpeechRecognitionEventLike {
  resultIndex: number
  results: { length: number; [index: number]: { [index: number]: { transcript: string } } }
}

export interface SpeechRecognitionInstance {
  lang: string
  continuous: boolean
  interimResults: boolean
  onresult: ((e: SpeechRecognitionEventLike) => void) | null
  onerror: ((e: { error?: string }) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
}

declare global {
  interface Window {
    mermaid?: MermaidInstance
    SpeechRecognition?: new () => SpeechRecognitionInstance
    webkitSpeechRecognition?: new () => SpeechRecognitionInstance
    __pomelozToggleTheme?: () => void
    __pomelozGetTheme?: () => string
  }
}

export {}
