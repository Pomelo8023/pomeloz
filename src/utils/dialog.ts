// 自定义 confirm/input 弹窗，替代浏览器原生 confirm/alert/prompt。
// 安全要求：所有标题/正文/placeholder 一律通过 textContent / 属性赋值写入，
// 绝不拼进 innerHTML（对话标题、路径等外部内容可能带 HTML，拼进去就是 XSS）。
const OVERLAY_STYLE = `
  position: fixed; inset: 0; z-index: 99999;
  background: rgba(0,0,0,0.6); backdrop-filter: blur(4px);
  display: flex; align-items: center; justify-content: center;
  animation: fadeIn 0.15s ease;
`
const BOX_STYLE = `
  background: #1a1a1a; border-radius: 16px; padding: 24px;
  max-width: 320px; width: 85%; border: 1px solid #333;
  box-shadow: 0 20px 60px rgba(0,0,0,0.5);
  animation: slideUp 0.2s ease;
`
const BTN_BASE = 'padding:8px 20px;border-radius:10px;font-size:14px;cursor:pointer;'
const BTN_CANCEL = BTN_BASE + 'border:1px solid #444;background:transparent;color:#aaa;'
const BTN_OK = BTN_BASE + 'border:none;background:var(--pomelo-grad-primary,linear-gradient(135deg,#FF9A4D,#F25B2A));color:#fff;font-weight:600;'

function createDialogShell() {
  const overlay = document.createElement('div')
  overlay.style.cssText = OVERLAY_STYLE
  const box = document.createElement('div')
  box.style.cssText = BOX_STYLE
  overlay.appendChild(box)
  return { overlay, box }
}

function appendTextDiv(box: HTMLElement, text: string, cssText: string) {
  const el = document.createElement('div')
  el.style.cssText = cssText
  el.textContent = text
  box.appendChild(el)
}

function appendActions(box: HTMLElement, cancelCls: string, okCls: string) {
  const row = document.createElement('div')
  row.style.cssText = 'display:flex;gap:12px;justify-content:flex-end;'
  const cancelBtn = document.createElement('button')
  cancelBtn.className = cancelCls
  cancelBtn.type = 'button'
  cancelBtn.style.cssText = BTN_CANCEL
  cancelBtn.textContent = '取消'
  const okBtn = document.createElement('button')
  okBtn.className = okCls
  okBtn.type = 'button'
  okBtn.style.cssText = BTN_OK
  okBtn.textContent = '确定'
  row.append(cancelBtn, okBtn)
  box.appendChild(row)
  return { cancelBtn, okBtn }
}

export function confirmDialog(message: string, title = '提示'): Promise<boolean> {
  return new Promise((resolve) => {
    const { overlay, box } = createDialogShell()
    appendTextDiv(box, title, 'font-size:16px;font-weight:600;color:#fff;margin-bottom:12px;')
    appendTextDiv(box, message, 'font-size:14px;color:#aaa;line-height:1.6;margin-bottom:20px;white-space:pre-wrap;')
    const { cancelBtn, okBtn } = appendActions(box, 'cf-cancel', 'cf-ok')

    document.body.appendChild(overlay)

    let settled = false
    const close = (result: boolean) => {
      if (settled) return
      settled = true
      overlay.remove()
      document.removeEventListener('keydown', onKey)
      resolve(result)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close(false)
    }
    document.addEventListener('keydown', onKey)

    cancelBtn.addEventListener('click', () => close(false))
    okBtn.addEventListener('click', () => close(true))
    overlay.addEventListener('click', (e) => { if (e.target === overlay) close(false) })
  })
}

export function toast(message: string, type: 'info' | 'error' | 'success' = 'info') {
  const colors = { info: '#888', error: '#e74c3c', success: '#22B573' }
  const el = document.createElement('div')
  el.style.cssText = `
    position: fixed; top: 20px; left: 50%; transform: translateX(-50%);
    z-index: 99999; padding: 10px 20px; border-radius: 10px;
    background: #1a1a1a; border: 1px solid ${colors[type]};
    color: #fff; font-size: 14px; box-shadow: 0 4px 20px rgba(0,0,0,0.4);
    animation: slideDown 0.2s ease;
  `
  el.textContent = message
  document.body.appendChild(el)
  setTimeout(() => el.remove(), 2500)
}

export function inputDialog(message: string, title = '请输入', placeholder = ''): Promise<string | null> {
  return new Promise((resolve) => {
    const { overlay, box } = createDialogShell()
    appendTextDiv(box, title, 'font-size:16px;font-weight:600;color:#fff;margin-bottom:12px;')
    appendTextDiv(box, message, 'font-size:14px;color:#aaa;margin-bottom:12px;white-space:pre-wrap;')

    const input = document.createElement('input')
    input.className = 'id-input'
    input.type = 'text'
    input.placeholder = placeholder
    input.style.cssText = `
      width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;
      border:1px solid #444;background:#2a2a2a;color:#fff;font-size:14px;
      outline:none;margin-bottom:20px;
    `
    box.appendChild(input)
    const { cancelBtn, okBtn } = appendActions(box, 'id-cancel', 'id-ok')

    document.body.appendChild(overlay)
    input.focus()

    let settled = false
    const close = (val: string | null) => {
      if (settled) return
      settled = true
      overlay.remove()
      document.removeEventListener('keydown', onGlobalKey)
      resolve(val)
    }
    const onGlobalKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close(null)
    }
    document.addEventListener('keydown', onGlobalKey)

    cancelBtn.addEventListener('click', () => close(null))
    okBtn.addEventListener('click', () => close(input.value.trim() || null))
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') close(input.value.trim() || null)
    })
  })
}

// 复制文本（兼容 HTTP 环境下 navigator.clipboard 不可用的情况）
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
    // fallback: 用 textarea + execCommand
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.cssText = 'position:fixed;top:-9999px;left:-9999px;opacity:0;'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(ta)
    return ok
  } catch {
    return false
  }
}
