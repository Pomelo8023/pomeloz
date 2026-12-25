import { afterEach, describe, expect, it, vi } from 'vitest'
import { confirmDialog, inputDialog } from '../dialog'
import { escapeHtml, renderMarkdown, renderECharts } from '../markdown'

vi.mock('../echartsLazy', () => ({
  initECharts: () => ({
    setOption: () => {
      throw new Error('<img src=x onerror="window.__echartsXss=1">')
    },
    resize: () => {},
  }),
}))

afterEach(() => {
  document.body.innerHTML = ''
})

describe('dialog XSS 防护', () => {
  it('confirmDialog 把标题与正文当纯文本渲染且不折叠换行', async () => {
    const p = confirmDialog('第一行\n\n第二行 <img src=x onerror="window.__dlgXss=1">', '<b>危险标题</b>')
    const box = document.querySelector('.cf-ok')!.closest('div[style]')!.parentElement as HTMLElement
    expect(document.querySelector('img')).toBeNull()
    expect(box.querySelector('b')).toBeNull()
    expect(box.textContent).toContain('<b>危险标题</b>')
    expect(box.textContent).toContain('<img src=x onerror="window.__dlgXss=1">')
    const msgDivs = Array.from(box.children).filter(el => el.tagName === 'DIV')
    const msgEl = msgDivs.find(el => el.textContent?.includes('第一行')) as HTMLElement
    expect(msgEl.style.whiteSpace).toBe('pre-wrap')
    ;(document.querySelector('.cf-ok') as HTMLButtonElement).click()
    expect(await p).toBe(true)
    expect(document.querySelector('.cf-ok')).toBeNull()
  })

  it('inputDialog placeholder 含引号与标签时不逃逸属性', async () => {
    const evil = '会话标题"><img src=x onerror="window.__inputXss=1">'
    const p = inputDialog('输入新的对话名称', '重命名对话', evil)
    const input = document.querySelector('.id-input') as HTMLInputElement
    expect(input).toBeTruthy()
    expect(input.placeholder).toBe(evil)
    expect(input.getAttribute('onerror')).toBeNull()
    expect(input.autofocus).toBe(false)
    expect(document.querySelector('img')).toBeNull()
    input.value = '  新对话名  '
    ;(document.querySelector('.id-ok') as HTMLButtonElement).click()
    expect(await p).toBe('新对话名')
  })
})

describe('markdown / 图表报错 XSS 防护', () => {
  it('escapeHtml 转义所有 HTML 敏感字符', () => {
    expect(escapeHtml('<b>"a" & \'b\'</b>')).toBe('&lt;b&gt;&quot;a&quot; &amp; &#39;b&#39;&lt;/b&gt;')
  })

  it('renderMarkdown 输出经 DOMPurify 过滤事件属性', () => {
    const html = renderMarkdown('hi <img src=x onerror="window.__mdXss=1"><script>window.__mdScript=1</script>')
    expect(html).not.toContain('onerror')
    expect(html).not.toContain('<script')
  })

  it('echarts 报错时错误信息作为文本展示而非 innerHTML', async () => {
    const container = document.createElement('div')
    const b64 = btoa(JSON.stringify({ series: [{ type: 'bar' }] }))
    container.innerHTML = `<div class="echarts-container" data-chart="${b64}"></div>`
    document.body.appendChild(container)
    await renderECharts(container)
    expect(container.querySelector('img')).toBeNull()
    expect((window as any).__echartsXss).toBeUndefined()
    const pre = container.querySelector('pre')
    expect(pre?.textContent).toContain('<img src=x onerror="window.__echartsXss=1">')
  })
})
