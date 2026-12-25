import { marked, Renderer, type Tokens } from 'marked'
// 只用常用语言包（common），别把 190 种语言全打进首包
import hljs from 'highlight.js/lib/common'
import katex from 'katex'
import DOMPurify from 'dompurify'
import 'katex/dist/katex.min.css'
import 'highlight.js/styles/github-dark.css'
import { copyText } from './dialog'

declare global {
  interface Window {
    __pomeloCopy: (btn: HTMLElement) => void
    __pomeloDownload: (btn: HTMLElement, code: string, lang: string) => void
  }
}

// 全局代码块复制函数（兼容 HTTP 环境）
window.__pomeloCopy = async function(btn: HTMLElement) {
  const code = btn.closest('.code-wrapper')?.querySelector('code')?.innerText || ''
  const ok = await copyText(code)
  if (ok) {
    const orig = btn.innerHTML
    btn.innerHTML = '<span style="font-size:11px">已复制</span>'
    setTimeout(() => { btn.innerHTML = orig }, 1500)
  }
}

// 全局代码块下载函数
window.__pomeloDownload = function(btn: HTMLElement, code: string, lang: string) {
  const ext: Record<string, string> = {
    python: 'py', shell: 'sh', bash: 'sh', sh: 'sh',
    js: 'js', javascript: 'js', json: 'json', html: 'html',
    css: 'css', vue: 'vue', ts: 'ts', markdown: 'md',
    text: 'txt', plaintext: 'txt',
  }
  const filename = `code.${ext[lang] || 'txt'}`
  const blob = new Blob([code], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
  const orig = btn.innerHTML
  btn.innerHTML = '<span style="font-size:11px">已下载</span>'
  setTimeout(() => { btn.innerHTML = orig }, 1500)
}

const renderer = new Renderer()

// mermaid 的默认配色在深色底上偏灰、线太细，节点也没有内边距，
// 手机上看着就是"一坨细线"。这里把字体、圆角、留白和对比度都调一遍。
const MERMAID_OPTIONS = {
  startOnLoad: false,
  theme: 'dark',
  securityLevel: 'strict',
  // 语法有误时别自带那颗红色炸弹：我们自己在下面降级成源码
  suppressErrorRendering: true,
  fontFamily: '-apple-system, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif',
  fontSize: 14,
  flowchart: {
    curve: 'basis',
    padding: 18,
    nodeSpacing: 45,
    rankSpacing: 55,
    // 不强行缩放到容器宽度：节点一多，整张图会被压成芝麻大小看不清。
    // 按自然尺寸（14px 字号）输出，外面用横向滚动 + 放大按钮看细节。
    useMaxWidth: false,
    htmlLabels: true,
  },
  sequence: { useMaxWidth: false, actorMargin: 55, messageMargin: 38 },
  class: { useMaxWidth: false },
  state: { useMaxWidth: false },
  themeVariables: {
    darkMode: true,
    background: 'transparent',
    fontFamily: '-apple-system, "PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif',
    fontSize: '14px',
    primaryColor: '#22301f',
    primaryTextColor: '#e9f2e4',
    primaryBorderColor: '#6f9a52',
    secondaryColor: '#242a33',
    secondaryTextColor: '#e6ebf2',
    secondaryBorderColor: '#4a5568',
    tertiaryColor: '#1b2129',
    tertiaryTextColor: '#dfe6ee',
    lineColor: '#7ba361',
    textColor: '#e6ebf2',
    nodeBorder: '#6f9a52',
    clusterBkg: 'rgba(255,255,255,0.035)',
    clusterBorder: '#40503a',
    edgeLabelBackground: '#151a15',
    titleColor: '#f2f7ee',
  },
}

export function escapeHtml(s: string): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

const escapeHtmlText = escapeHtml

// mermaid 语法写错时的兜底：保留原始代码（还能复制、还能看懂），
// 只加一行说明。以前是 mermaid 自己插一张红炸弹图，源码直接被吞掉。
// mermaid v12 只认 [A-Za-z][A-Za-z0-9_-]* 当 subgraph id。模型特别爱写
// `subgraph 🦋["蝴蝶"]`，一个 emoji 就让整张图 Lexical error。
// subgraph 的 id 不会被别处引用，改名绝对安全：换成 SG_pzN，原来的名字并进标签。
export function repairMermaidSource(src: string): string {
  if (!src) return src
  let n = 0
  return src
    .split('\n')
    .map(line => {
      const m = line.match(/^(\s*)subgraph\s+([^\s[]+)\s*(\[.*\])?\s*$/)
      if (!m) return line
      const [, indent, id, label] = m
      if (/^[A-Za-z][A-Za-z0-9_-]*$/.test(id)) return line
      const safe = `SG_pz${++n}`
      const lab = label || `["${id.replace(/["[\]]/g, '')}"]`
      return `${indent}subgraph ${safe}${lab}`
    })
    .join('\n')
}

export function mermaidFallbackHtml(code: string, message: string): string {
  const short = (message || '').split('\n')[0].slice(0, 120)
  return `<div class="mermaid-fallback">`
    + `<div class="mermaid-fallback__tip">图表语法有误，已保留原始代码${short ? `：${escapeHtmlText(short)}` : ''}</div>`
    + `<pre class="mermaid-fallback__code">${escapeHtmlText(code)}</pre>`
    + `</div>`
}

// 代码块顶栏按钮：全部用 data-* + 事件委托，不再用 inline onclick。
// inline onclick 会被 DOMPurify 剥掉，导致"回复打完字后复制/下载/运行全部失灵"。
function codeToolbar(displayLang: string, lang: string, code: string): string {
  const encoded = encodeURIComponent(code)
  const runBtn = ['python','shell','bash','sh','js','javascript'].includes(lang)
    ? `<button class="run-btn" data-action="run-code" data-lang="${lang}" data-code="${encoded}">运行</button>` : ''
  return `<div class="code-topbar"><span class="code-lang-label">${displayLang}</span>`
    + `<span class="code-topbar__spacer"></span>`
    + `<button class="code-icon-btn" data-action="copy-code" title="复制"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button>`
    + `<button class="code-icon-btn" data-action="download-code" data-code="${encoded}" data-lang="${lang}" title="下载"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg></button>`
    + runBtn + `</div>`
}

// 图表原始源码的保存/还原：DOMPurify 会去掉内联事件，源码放在 data-source 里，
// 顶栏「复制源码」才不会复制到渲染后的文字/CSS。
const encodeChartSource = (src: string) => btoa(unescape(encodeURIComponent(src)))
const decodeChartSource = (src: string) => {
  try {
    return decodeURIComponent(escape(atob(src)))
  } catch {
    return src
  }
}

renderer.code = function (token: Tokens.Code) {
  const code = typeof token === 'string' ? token : (token.text || '')
  const language = typeof token === 'string' ? undefined : (token.lang || undefined)

  // 空代码围栏（常见于模型把自带 ``` 的 README 又套了一层 markdown，
  // 结尾多出一个孤立围栏）不要渲染成带复制/下载按钮的空「文本」框。
  if (!code.trim()) return ''

  if (language === 'mermaid') return `<div class="mermaid-container" data-source="${encodeChartSource(code)}">${code}</div>`
  if (language === 'echarts') return `<div class="echarts-container" data-chart='${btoa(unescape(encodeURIComponent(code)))}'></div>`
  if (language === 'svg') {
    // 允许前面带 XML 声明/注释/空行：模型常写成 <?xml ...?>\n<svg ...>
    const body = code.replace(/^\s*<\?xml[^>]*\?>/i, '').trim()
    if (body.startsWith('<svg') && body.includes('</svg>')) {
      return `<div class="svg-container" data-source="${encodeChartSource(code)}">${body}</div>`
    }
    return `<div class="code-wrapper">${codeToolbar('svg', 'svg', code)}<pre class="code-block"><code>${code}</code></pre></div>`
  }

  const lang = language && hljs.getLanguage(language) ? language : 'plaintext'
  const langLabelText: Record<string, string> = {
    plaintext: '文本', text: '文本', txt: '文本',
    python: 'Python', py: 'Python',
    shell: 'Shell', bash: 'Bash', sh: 'Shell',
    javascript: 'JS', js: 'JS', typescript: 'TS', ts: 'TS',
    json: 'JSON', html: 'HTML', css: 'CSS', vue: 'Vue',
    markdown: 'Markdown', md: 'Markdown',
    mermaid: '图表', echarts: '图表',
  }
  const displayLang = langLabelText[lang] || lang.toUpperCase()
  const lineCount = code.split('\n').length
  const needFold = lineCount > 20
  try {
    const highlighted = hljs.highlight(code, { language: lang }).value
    const body = `<pre class="code-block${needFold ? ' code-block--folded' : ''}"><code class="hljs language-${lang}">${highlighted}</code></pre>`
      + (needFold ? `<button class="code-expand-btn" data-action="expand-code">展开全部 ${lineCount} 行</button>` : '')
    return `<div class="code-wrapper">${codeToolbar(displayLang, lang, code)}${body}</div>`
  } catch {
    return `<div class="code-wrapper">${codeToolbar(displayLang, lang, code)}<pre class="code-block"><code>${escapeHtml(code)}</code></pre></div>`
  }
}

marked.use({ renderer, breaks: true, gfm: true })

/**
 * 修复不完整的 Markdown（流式时）
 */
function repairMarkdown(text: string): string {
  // 未闭合的代码块：补上 ```
  const fenceCount = (text.match(/```/g) || []).length
  if (fenceCount % 2 === 1) {
    text += '\n```'
  }
  // 未闭合的表格：不处理，marked会容错
  return text
}

function renderMath(html: string): string {
  // 先把 <pre>/<code> 整段挖出来，避免代码里的 $、\$、模板字符串被当成公式
  const codeBlocks: string[] = []
  const masked = html.replace(/<(pre|code)[\s\S]*?<\/\1>/g, (m) => {
    codeBlocks.push(m)
    return `\u0000CODE${codeBlocks.length - 1}\u0000`
  })

  let out = masked.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => {
    try { return katex.renderToString(tex.trim(), { displayMode: true, throwOnError: false }) } catch { return _ }
  })
  // 行内公式：要求 $ 前后不是空白/数字，尽量避开 "$5 和 $10" 这种金额
  out = out.replace(/(^|[^\d$\w])\$([^\s$][^$\n]*?)\$(?=[^\d]|$)/g, (_, pre, tex) => {
    try { return pre + katex.renderToString(tex.trim(), { displayMode: false, throwOnError: false }) } catch { return `${pre}$${tex}$` }
  })

  // eslint-disable-next-line no-control-regex -- 用 \u0000 当占位符，藏住代码块不被二次渲染
  return out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codeBlocks[Number(i)] || '')
}

export function renderMarkdown(text: string, isStreaming = false): string {
  if (!text) return ''
  try {
    // 过滤模型多嘴输出的 [TOOL CALL: xxx]
    text = text.replace(/\[TOOL CALL:[^\]]*\]\n?/g, '')
    // 流式时修复不完整语法
    const input = isStreaming ? repairMarkdown(text) : text
    let result = marked.parse(input) as string
    result = result.replace(/<table>/g, '<div class="table-wrapper"><div class="table-toolbar"><span class="table-toolbar__title">表格</span><span class="table-toolbar__actions"><button class="table-action-btn" data-action="copy-table"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button><button class="table-action-btn" data-action="export-csv"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg></button></span></div><div class="table-scroll"><table>').replace(/<\/table>/g, '</table></div></div>')
    result = renderMath(result)
    // 流式和最终态都必须净化：否则模型输出的半截 HTML 会把整页布局搞乱
    // SVG 白名单要够用，不然"彩色矢量图"进来就变成黑白线框：
    // 渐变要 defs/linearGradient/stop，形状要 ellipse/圆角 rx/ry，
    // 摆放要 transform，配色要 opacity 系列，文字要 text-anchor/font-size。
    return DOMPurify.sanitize(result, {
      ADD_TAGS: ['svg','path','circle','rect','line','polyline','polygon','g','text','tspan','button',
                 'ellipse','defs','linearGradient','radialGradient','stop','clipPath','clippath',
                 'title','desc','marker','pattern'],
      ADD_ATTR: ['viewBox','viewbox','xmlns','fill','stroke','stroke-width','d','cx','cy','r','rx','ry',
                 'x','y','width','height','x1','y1','x2','y2','points','data-action','data-code','data-lang',
                 'class','data-chart','data-source','data-rendered',
                 'opacity','fill-opacity','fill-rule','stroke-opacity','stroke-linecap','stroke-linejoin',
                 'stroke-dasharray','stroke-dashoffset','transform','transform-origin',
                 'stop-color','stop-opacity','offset','gradientUnits','gradientTransform',
                 'text-anchor','dominant-baseline','font-size','font-family','font-weight','font-style',
                 'letter-spacing','preserveAspectRatio','clip-path','id','xlink:href','href'],
    })
  } catch {
    return `<p>${escapeHtml(text)}</p>`
  }
}

function makeZoomable(wrapper: HTMLElement, content: HTMLElement) {
  let scale = 1
  let tx = 0
  let ty = 0
  let lastTouch = { x: 0, y: 0 }
  let lastDist = 0

  function apply() {
    content.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`
  }

  wrapper.addEventListener('touchstart', (e: TouchEvent) => {
    if (!wrapper.classList.contains('chart-wrapper--zoomed')) return
    e.preventDefault()
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX
      const dy = e.touches[0].clientY - e.touches[1].clientY
      lastDist = Math.sqrt(dx * dx + dy * dy)
    } else if (e.touches.length === 1) {
      lastTouch = { x: e.touches[0].clientX, y: e.touches[0].clientY }
    }
  }, { passive: false })

  wrapper.addEventListener('touchmove', (e: TouchEvent) => {
    if (!wrapper.classList.contains('chart-wrapper--zoomed')) return
    if (e.touches.length === 1) {
      e.preventDefault()
      const x = e.touches[0].clientX
      const y = e.touches[0].clientY
      tx += x - lastTouch.x
      ty += y - lastTouch.y
      lastTouch = { x, y }
      apply()
    } else if (e.touches.length === 2) {
      e.preventDefault()
      const dx = e.touches[0].clientX - e.touches[1].clientX
      const dy = e.touches[0].clientY - e.touches[1].clientY
      const dist = Math.sqrt(dx * dx + dy * dy)
      if (lastDist > 0) {
        scale = Math.max(0.5, Math.min(5, scale * dist / lastDist))
        apply()
      }
      lastDist = dist
    }
  }, { passive: false })

  wrapper.addEventListener('touchend', (e: TouchEvent) => {
    if (e.touches.length === 0) lastDist = 0
  })

  // 双击重置（只在 zoomed 模式下）
  wrapper.addEventListener('dblclick', () => {
    if (!wrapper.classList.contains('chart-wrapper--zoomed')) return
    scale = 1
    tx = 0
    ty = 0
    apply()
  })
}

function normalizeSvgViewBox(el: Element) {
  const svg = el.querySelector('svg') as SVGSVGElement | null
  if (!svg) return
  try {
    // 模型手写 SVG 常把 viewBox 高度写小（比如内容画到 y=538，viewBox 只到 520），
    // 默认 overflow:hidden 会把底部元素直接切掉。按真实内容包围盒把 viewBox 撑大一点，绝不缩小。
    const b = svg.getBBox()
    if (!b || !isFinite(b.x) || !isFinite(b.y) || b.width <= 0 || b.height <= 0) return
    const vb = svg.viewBox?.baseVal
    if (!vb || vb.width <= 0 || vb.height <= 0) {
      const pad = 4
      svg.setAttribute('viewBox', `${b.x - pad} ${b.y - pad} ${b.width + pad * 2} ${b.height + pad * 2}`)
      return
    }
    const left = vb.x
    const top = vb.y
    const right = vb.x + vb.width
    const bottom = vb.y + vb.height
    const needLeft = Math.max(0, left - b.x)
    const needTop = Math.max(0, top - b.y)
    const needRight = Math.max(0, b.x + b.width - right)
    const needBottom = Math.max(0, b.y + b.height - bottom)
    if (needLeft < 0.5 && needTop < 0.5 && needRight < 0.5 && needBottom < 0.5) return
    const pad = 4
    const nx = Math.min(left, b.x) - pad
    const ny = Math.min(top, b.y) - pad
    const nr = Math.max(right, b.x + b.width) + pad
    const nb = Math.max(bottom, b.y + b.height) + pad
    svg.setAttribute('viewBox', `${nx} ${ny} ${nr - nx} ${nb - ny}`)
    // 如果原图有一张铺满 viewBox 的背景底板，把它同步撑大，避免新增的边条露出透明底
    const bg = Array.from(svg.querySelectorAll('rect')).find(rc => {
      const x = parseFloat(rc.getAttribute('x') || '0')
      const y = parseFloat(rc.getAttribute('y') || '0')
      const w = parseFloat(rc.getAttribute('width') || '0')
      const h = parseFloat(rc.getAttribute('height') || '0')
      return x <= left + 1 && y <= top + 1 && x + w >= right - 1 && y + h >= bottom - 1 && w >= vb.width * 0.9 && h >= vb.height * 0.9
    })
    if (bg) {
      bg.setAttribute('x', String(nx))
      bg.setAttribute('y', String(ny))
      bg.setAttribute('width', String(nr - nx))
      bg.setAttribute('height', String(nb - ny))
    }
  } catch {
    /* getBBox 在元素未挂载/display:none 时会抛错，忽略即可 */
  }
}

export async function renderMermaid(container: HTMLElement) {
  const allEls = container.querySelectorAll<HTMLElement>('.mermaid-container:not([data-rendered]):not([data-rendering]), .svg-container:not([data-rendered]):not([data-rendering])')
  if (!allEls.length) return
  const els = Array.from(allEls)

  // 先同步套好 wrapper 和工具栏：SVG 与图表操作区立刻出现，
  // 不被 mermaid 大 chunk 的动态 import / 解析阻塞；再做耗时的 mermaid 渲染。
  els.forEach(el => {
    if (!el.dataset.source) el.dataset.source = encodeChartSource(el.textContent || '')
    if (el.classList.contains('svg-container')) normalizeSvgViewBox(el)
    el.setAttribute('data-rendered', 'true')
    el.removeAttribute('data-rendering')
    // 已经被别人套过 wrapper 就别再套一层（历史渲染和流式渲染会撞车）
    if (el.parentElement?.classList.contains('chart-wrapper')) return
    const sourceCode = decodeChartSource(el.dataset.source || '')
    // 空代码块不配状态栏，否则页面上会多出一个光秃秃的「图表」框
    if (!sourceCode.trim() && !el.querySelector('svg')) return
    // 加 wrapper
    const wrapper = document.createElement('div')
    wrapper.className = 'chart-wrapper'
    el.parentNode?.insertBefore(wrapper, el)
    // 顶栏
    const toolbar = document.createElement('div')
    toolbar.className = 'chart-toolbar'
    toolbar.innerHTML = `<span class="chart-toolbar__title">图表</span>
        <span class="chart-toolbar__actions">
          <button class="chart-toolbar__btn" data-act="copy" title="复制源码"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg></button>
          <button class="chart-toolbar__btn" data-act="download" title="下载PNG"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg></button>
          <button class="chart-toolbar__btn" data-act="zoom" title="放大"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/></svg></button>
        </span>`
    wrapper.appendChild(toolbar)
    wrapper.appendChild(el)

    toolbar.querySelector<HTMLElement>('[data-act="copy"]')!.onclick = async (e) => {
      e.stopPropagation()
      const ok = await copyText(sourceCode)
      const btn = toolbar.querySelector<HTMLElement>('[data-act="copy"]')!
      if (ok) {
        btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>'
        setTimeout(() => {
          btn.innerHTML = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
        }, 1500)
      }
    }
    toolbar.querySelector<HTMLElement>('[data-act="download"]')!.onclick = (e) => {
      e.stopPropagation()
      const svg = el.querySelector('svg')
      if (!svg) return
      const serializer = new XMLSerializer()
      const svgStr = serializer.serializeToString(svg)
      const img = new Image()
      const blob = new Blob([svgStr], {type: 'image/svg+xml;charset=utf-8'})
      const url = URL.createObjectURL(blob)
      img.onload = () => {
        const canvas = document.createElement('canvas')
        canvas.width = svg.width.baseVal.value || 800
        canvas.height = svg.height.baseVal.value || 600
        const ctx = canvas.getContext('2d')!
        ctx.fillStyle = '#fff'
        ctx.fillRect(0, 0, canvas.width, canvas.height)
        ctx.drawImage(img, 0, 0)
        URL.revokeObjectURL(url)
        canvas.toBlob((b) => {
          if (!b) return
          const a = document.createElement('a')
          a.href = URL.createObjectURL(b)
          a.download = 'chart.png'
          a.click()
        })
      }
      img.src = url
    }
    const zoomBtn = toolbar.querySelector<HTMLElement>('[data-act="zoom"]')!
    // 放大时的关闭按钮
    let closeBtn: HTMLButtonElement | null = null
    zoomBtn.onclick = (e) => {
      e.stopPropagation()
      const isZoomed = wrapper.classList.toggle('chart-wrapper--zoomed')
      document.body.classList.toggle('chart-zoomed', isZoomed)
      if (!isZoomed) {
        el.style.transform = ''
        closeBtn?.remove()
        closeBtn = null
      } else {
        // 创建右上角关闭按钮
        closeBtn = document.createElement('button')
        closeBtn.className = 'chart-close-btn'
        closeBtn.style.cssText = 'position:fixed;top:20px;right:20px;width:40px;height:40px;border-radius:50%;background:rgba(255,255,255,0.15);border:none;color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer;z-index:10000;'
        closeBtn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
        closeBtn.onclick = (ev) => {
          ev.stopPropagation()
          zoomBtn.click()
        }
        document.body.appendChild(closeBtn)
      }
    }
    wrapper.addEventListener('click', (e) => {
      if (e.target === wrapper && wrapper.classList.contains('chart-wrapper--zoomed')) {
        zoomBtn.dispatchEvent(new Event('click'))
      }
    })
    makeZoomable(wrapper, el)
  })

  // 只有 mermaid 容器需要等待大 chunk 和异步渲染
  const mermaidEls = els.filter(el => el.classList.contains('mermaid-container'))
  if (!mermaidEls.length) return
  try {
    let mermaid = window.mermaid
    if (!mermaid) {
      const mod = await import('mermaid')
      mermaid = mod.default as unknown as NonNullable<typeof window.mermaid>
      mermaid.initialize(MERMAID_OPTIONS)
      window.mermaid = mermaid
    }
    // 一个容器一个容器地渲染：mermaid.run 是整批走的，只要有一张图语法错，
    // 后面的全部不画，而且会把错误图直接插进消息里。
    let seq = 0
    for (const el of mermaidEls) {
      const src = (el.textContent || '').trim()
      if (!src) continue
      try {
        // 先修掉 subgraph 的非法 id，再交给 mermaid；失败时展示的是**原始**代码
        const out = await mermaid.render(`pz-mmd-${Date.now()}-${seq++}`, repairMermaidSource(src))
        el.innerHTML = out?.svg || ''
      } catch (err) {
        el.innerHTML = mermaidFallbackHtml(src, (err as Error)?.message || '')
        el.classList.add('mermaid-container--failed')
      }
    }
  } catch(e) {
    // mermaid chunk 加载失败只影响 mermaid 图，已经渲染好的 SVG 图保持不动
    mermaidEls.forEach(el => {
      const code = decodeChartSource(el.dataset.source || '') || el.textContent || ''
      renderChartError(el, `图表渲染失败: ${(e as Error)?.message || ''}`, code)
    })
  }
}

function renderChartError(el: HTMLElement, message: string, rawSource = '') {
  const pre = document.createElement('pre')
  pre.style.cssText = 'background:#1a1a2e;color:#e94560;padding:12px;border-radius:8px;font-size:12px;overflow-x:auto;white-space:pre-wrap'
  pre.textContent = rawSource ? `${message}\n\n--- 原始代码 ---\n${rawSource}` : message
  el.replaceChildren(pre)
}

function decodeChartData(b64: string): string {
  try {
    return decodeURIComponent(escape(atob(b64)))
  } catch {
    return ''
  }
}

export async function renderECharts(container: HTMLElement) {
  const els = container.querySelectorAll<HTMLElement>('.echarts-container:not([data-rendered]):not([data-rendering])')
  if (!els.length) return
  els.forEach(el => el.setAttribute('data-rendering', '1'))
  try {
    const { initECharts } = await import('./echartsLazy')
    els.forEach(el => {
      try {
        const raw = decodeChartData(el.dataset.chart || '')
        const option = JSON.parse(raw)
        if (!option.series) option.series = []
        el.style.height = '400px'
        const chart = initECharts(el)
        chart.setOption(option)
        el.setAttribute('data-rendered', 'true')
        el.removeAttribute('data-rendering')
        // 加 wrapper + 状态栏（已套过就跳过，别叠第二层）
        if (el.parentElement?.classList.contains('chart-wrapper')) return
        const wrapper = document.createElement('div')
        wrapper.className = 'chart-wrapper'
        el.parentNode?.insertBefore(wrapper, el)
        wrapper.appendChild(el)
        chart.resize()

        // 状态栏：标题 + 复制 + 下载 + 放大
        const toolbar = document.createElement('div')
        toolbar.className = 'chart-toolbar'
        toolbar.innerHTML = `<span class="chart-toolbar__title">图表</span>`
        wrapper.insertBefore(toolbar, el)

        const copyBtn = document.createElement('button')
        copyBtn.className = 'chart-toolbar__btn'
        copyBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
        copyBtn.onclick = async () => {
          await copyText(raw)
          copyBtn.innerHTML = '<span style="font-size:12px">已复制</span>'
          setTimeout(() => { copyBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>' }, 1500)
        }
        toolbar.appendChild(copyBtn)

        const dlBtn = document.createElement('button')
        dlBtn.className = 'chart-toolbar__btn'
        dlBtn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>'
        dlBtn.onclick = () => {
          const blob = new Blob([raw], { type: 'application/json' })
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a')
          a.href = url; a.download = 'chart.json'; a.click()
          URL.revokeObjectURL(url)
        }
        toolbar.appendChild(dlBtn)

        const btn = document.createElement('button')
        btn.className = 'chart-zoom-btn'
        btn.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/></svg>'
        btn.onclick = (e) => {
          e.stopPropagation()
          const isZoomed = wrapper.classList.toggle('chart-wrapper--zoomed')
          document.body.classList.toggle('chart-zoomed', isZoomed)
          btn.innerHTML = isZoomed
            ? '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>'
            : '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/><line x1="11" y1="8" x2="11" y2="14"/><line x1="8" y1="11" x2="14" y2="11"/></svg>'
          if (!isZoomed) { el.style.transform = '' }
        }
        btn.addEventListener('touchstart', (e) => e.stopPropagation())
        btn.addEventListener('touchmove', (e) => e.stopPropagation())
        btn.addEventListener('touchend', (e) => e.stopPropagation())
        wrapper.appendChild(btn)
        makeZoomable(wrapper, el)
      } catch(e) {
        el.removeAttribute('data-rendering')
        el.setAttribute('data-rendered', 'true')
        renderChartError(el, `图表渲染失败: ${(e as Error)?.message || ''}`, decodeChartData(el.dataset.chart || ''))
      }
    })
  } catch(e) {
    els.forEach(el => {
      el.removeAttribute('data-rendering')
      el.setAttribute('data-rendered', 'true')
      renderChartError(el, `echarts 加载失败: ${(e as Error)?.message || ''}`)
    })
  }
}
