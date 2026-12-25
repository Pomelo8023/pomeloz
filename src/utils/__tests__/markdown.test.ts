import { describe, it, expect } from 'vitest'
import { renderMarkdown, renderMermaid, mermaidFallbackHtml, repairMermaidSource } from '@/utils/markdown'

describe('renderMarkdown', () => {
  it('should render plain text', () => {
    const result = renderMarkdown('Hello World')
    expect(result).toContain('Hello World')
  })

  it('should render bold text', () => {
    const result = renderMarkdown('**bold**')
    expect(result).toContain('<strong>bold</strong>')
  })

  it('should render italic text', () => {
    const result = renderMarkdown('*italic*')
    expect(result).toContain('<em>italic</em>')
  })

  it('should render headings', () => {
    const result = renderMarkdown('# Heading 1')
    expect(result).toContain('<h1')
    expect(result).toContain('Heading 1')
  })

  it('should render code blocks', () => {
    const result = renderMarkdown('```python\nprint("hello")\n```')
    expect(result).toContain('<code')
    expect(result).toContain('print')
  })

  it('should render inline code', () => {
    const result = renderMarkdown('Use `console.log()`')
    expect(result).toContain('<code>console.log()</code>')
  })

  it('should render links', () => {
    const result = renderMarkdown('[Google](https://google.com)')
    expect(result).toContain('href="https://google.com"')
    expect(result).toContain('Google')
  })

  it('should render unordered lists', () => {
    const result = renderMarkdown('- item 1\n- item 2')
    expect(result).toContain('<ul>')
    expect(result).toContain('item 1')
    expect(result).toContain('item 2')
  })

  it('should render ordered lists', () => {
    const result = renderMarkdown('1. first\n2. second')
    expect(result).toContain('<ol>')
    expect(result).toContain('first')
    expect(result).toContain('second')
  })

  it('should render tables', () => {
    const table = '| Name | Age |\n|------|-----|\n| Alice | 30 |'
    const result = renderMarkdown(table)
    expect(result).toContain('<table>')
    expect(result).toContain('Name')
    expect(result).toContain('Alice')
  })

  it('should render blockquotes', () => {
    const result = renderMarkdown('> This is a quote')
    expect(result).toContain('<blockquote>')
    expect(result).toContain('This is a quote')
  })

  it('should handle empty string', () => {
    const result = renderMarkdown('')
    expect(result).toBe('')
  })

  it('should sanitize HTML to prevent XSS', () => {
    const result = renderMarkdown('<script>alert("xss")</script>')
    expect(result).not.toContain('<script>')
  })

  it('空代码围栏不渲染成空的文本代码框', () => {
    const result = renderMarkdown('```text\n```', false)
    expect(result).not.toContain('code-wrapper')
    expect(result).not.toContain('code-topbar')
  })

  it('嵌套 markdown 围栏结尾孤立围栏不显示空「文本」框', () => {
    // 模型把含 ``` 的 README 整段包进 ```markdown，结尾会多出一个空围栏
    const message = '内容如下：\n\n```markdown\n# 标题\n\n```bash\nnpm test\n```\n\nMIT\n```'
    const result = renderMarkdown(message, false)
    expect(result).not.toContain('>文本<')
    expect(result).not.toContain('class="code-lang-label">文本<')
    expect(result).not.toContain('language-plaintext"></code></pre>')
    expect(result).toContain('MIT')
  })
})

describe('renderMermaid 防重复套壳', () => {
  it('并发渲染同一个节点只生成一个「图表」状态栏', async () => {
    const box = document.createElement('div')
    const el = document.createElement('div')
    el.className = 'svg-container'
    el.textContent = '<svg></svg>'
    box.appendChild(el)
    document.body.appendChild(box)

    // 流式结束、状态变化、历史加载三方会同时触发，必须做到幂等
    await Promise.all([renderMermaid(box), renderMermaid(box), renderMermaid(box)])

    expect(box.querySelectorAll('.chart-toolbar').length).toBe(1)
    expect(box.querySelectorAll('.chart-wrapper').length).toBe(1)
    box.remove()
  })

  it('空代码块不生成状态栏', async () => {
    const box = document.createElement('div')
    const el = document.createElement('div')
    el.className = 'svg-container'
    el.textContent = '   '
    box.appendChild(el)

    await renderMermaid(box)

    expect(box.querySelectorAll('.chart-toolbar').length).toBe(0)
  })

  it('mermaid 还在异步渲染时，同消息里的 SVG 和图表工具栏已同步出现', async () => {
    const box = document.createElement('div')
    const mmd = document.createElement('div')
    mmd.className = 'mermaid-container'
    mmd.textContent = 'graph TB\n  A --> B'
    const svg = document.createElement('div')
    svg.className = 'svg-container'
    svg.textContent = '<svg viewBox="0 0 10 10"><rect width="10" height="10"/></svg>'
    box.appendChild(mmd)
    box.appendChild(svg)
    document.body.appendChild(box)

    const prev = (window as any).mermaid
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    ;(window as any).mermaid = {
      initialize() {},
      async render() {
        await gate
        return { svg: '<svg><text>od</text></svg>' }
      },
    }
    try {
      const pending = renderMermaid(box)
      // 不等待 mermaid：wrapper 和工具栏必须已经就位，SVG 不被大 chunk 阻塞
      expect(box.querySelectorAll('.chart-wrapper').length).toBe(2)
      expect(box.querySelectorAll('.chart-toolbar').length).toBe(2)
      release()
      await pending
      expect(mmd.querySelector('svg')).toBeTruthy()
    } finally {
      release()
      if (prev) (window as any).mermaid = prev
      else delete (window as any).mermaid
      box.remove()
    }
  })
})


describe('正文里的文件名不能被截断', () => {
  it('一句里出现两个 xxx.vue / xxx.css 也要完整保留', () => {
    const text = '我注意到 ChatView 里有个 88KB 的 ChatView.vue 文件和对应的 56KB 的 ChatView.css。'
    const html = renderMarkdown(text, false)
    expect(html).toContain('ChatView.vue')
    expect(html).toContain('ChatView.css')
    expect(html.replace(/<[^>]+>/g, '')).toContain('文件和对应的')
  })
})

describe('彩色矢量图（```svg）', () => {
  const svg = `<svg viewBox="0 0 200 100" xmlns="http://www.w3.org/2000/svg">
  <defs><linearGradient id="g1"><stop offset="0" stop-color="#ff5f6d"/><stop offset="1" stop-color="#ffc371"/></linearGradient></defs>
  <ellipse cx="100" cy="50" rx="60" ry="35" fill="url(#g1)"/>
  <rect x="10" y="10" width="40" height="20" rx="6" fill="#4ade80" opacity="0.8"/>
  <text x="100" y="55" text-anchor="middle" font-size="16" fill="#fff">小狗</text>
</svg>`

  it('渐变、椭圆、圆角、透明度、中文全都留着（少一个就变黑白线框）', () => {
    const html = renderMarkdown('```svg\n' + svg + '\n```')
    expect(html).toContain('class="svg-container"')
    for (const t of ['linearGradient', 'stop-color', '<ellipse', '<rect', '<text',
      '小狗', 'opacity="0.8"', 'text-anchor', 'fill="url(#g1)"']) {
      expect(html).toContain(t)
    }
  })

  it('svg 里的脚本和事件属性照样被清掉', () => {
    const html = renderMarkdown('```svg\n<svg viewBox="0 0 10 10" onload="alert(1)"><script>alert(1)</script><rect width="5" height="5" fill="#f00"/></svg>\n```')
    expect(html).toContain('<rect')
    expect(html).toContain('fill="#f00"')
    expect(html).not.toContain('onload')
    expect(html).not.toContain('alert(1)')
  })

  it('带 XML 声明也能识别成矢量图，而不是普通代码块', () => {
    const html = renderMarkdown('```svg\n<?xml version="1.0"?>\n<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="#f00"/></svg>\n```')
    expect(html).toContain('class="svg-container"')
    expect(html).toContain('fill="#f00"')
  })

  it('SVG/Mermaid 原始源码保存在 data-source 里，供图表顶栏复制源码', () => {
    const svgHtml = renderMarkdown('```svg\n' + svg + '\n```')
    const svgMatch = svgHtml.match(/data-source="([^"]+)"/)
    expect(svgMatch).toBeTruthy()
    expect(decodeURIComponent(escape(atob(svgMatch![1])))).toContain('<svg viewBox="0 0 200 100"')

    const mmdCode = 'graph TB\n  A[开始] --> B[结束]'
    const mmdHtml = renderMarkdown('```mermaid\n' + mmdCode + '\n```', false)
    const mmdMatch = mmdHtml.match(/data-source="([^"]+)"/)
    expect(mmdMatch).toBeTruthy()
    expect(decodeURIComponent(escape(atob(mmdMatch![1])))).toBe(mmdCode)
  })
})

describe('mermaid 源码整形（repairMermaidSource）', () => {
  it('emoji / 中文当 subgraph id 时换成安全 id，名字并进标签', () => {
    const out = repairMermaidSource('graph TB\n    subgraph 🦋["蝴蝶"]\n        A["x"]\n    end')
    expect(out).toContain('subgraph SG_pz1["蝴蝶"]')
    expect(out).not.toContain('subgraph 🦋')
  })

  it('没写标签时补一个，名字不丢', () => {
    const out = repairMermaidSource('graph TB\n  subgraph 蝴蝶\n    A\n  end')
    expect(out).toContain('subgraph SG_pz1["蝴蝶"]')
  })

  it('本来就合法的 subgraph 一个字都不动', () => {
    const src = 'graph TB\n  subgraph S1 ["蝴蝶"]\n    A --> B\n  end'
    expect(repairMermaidSource(src)).toBe(src)
  })

  it('多个非法 subgraph 依次编号，普通节点行不受影响', () => {
    const out = repairMermaidSource('graph TB\nsubgraph 🦋["上"]\nA\nend\nsubgraph 🐝["下"]\nB\nend')
    expect(out).toContain('subgraph SG_pz1["上"]')
    expect(out).toContain('subgraph SG_pz2["下"]')
    expect(out).toContain('\nA\n')
  })
})

describe('mermaid 代码块', () => {
  it('多行结构必须原样进容器（换行丢了 mermaid 一定语法报错）', () => {
    const html = renderMarkdown('```mermaid\ngraph TB\n  subgraph DogBox["小狗"]\n    Ear[耳朵]\n  end\n```', false)
    expect(html).toContain('class="mermaid-container"')
    expect(html).toContain('graph TB')
    // 至少保留 3 个换行，且 graph 和 subgraph 不同行
    expect((html.match(/\n/g) || []).length).toBeGreaterThanOrEqual(3)
    expect(html).not.toMatch(/graph TBsubgraph/)
  })

  it('语法有误时降级成源码，不把 html 当标签渲染', () => {
    const out = mermaidFallbackHtml('graph TB\n  A --> B', 'Lexical error: <bad> & worse')
    expect(out).toContain('mermaid-fallback__code')
    expect(out).toContain('A --&gt; B')
    expect(out).toContain('&lt;bad&gt;')
    expect(out).toContain('&amp; worse')
    expect(out).not.toContain('<bad>')
  })
})
