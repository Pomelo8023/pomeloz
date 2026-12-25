/**
 * 用 mermaid 自己的解析器当裁判：证明"模型写的 emoji subgraph id"确实报错，
 * 而且修复函数能让它重新变成合法图。比单纯断言字符串可靠。
 */
import { describe, it, expect } from 'vitest'
import mermaid from 'mermaid'
import { repairMermaidSource } from '../markdown'

// 取自手机端真实出错的回复
const BAD = `graph TB
    subgraph 🦋["蝴蝶"]
        LEFT["左翅 = 端三壳PWA / APK / 桌面"]
        BODY["身子 = FastAPI 后端"]
        RIGHT["右翅 = 工具四件套"]
    end`

describe('mermaid 语法修复', () => {
  it('emoji 当 subgraph id：原样必然报 Lexical error', async () => {
    let msg = ''
    try {
      await mermaid.parse(BAD)
    } catch (e: any) {
      msg = String(e?.message || e)
    }
    expect(msg).toContain('Lexical error')
  })

  it('修复后能被 mermaid 正常解析（还画得出来）', async () => {
    const fixed = repairMermaidSource(BAD)
    expect(fixed).toContain('subgraph SG_pz1["蝴蝶"]')
    expect(fixed).not.toContain('🦋["蝴蝶"]')
    const parsed = await mermaid.parse(fixed)
    expect(parsed).toBeTruthy()
  })

  it('合法源码一个字不改，避免把好图改坏', async () => {
    const ok = 'graph TB\n  subgraph S1 ["蝴蝶"]\n    A["左翅"] --> B["身子"]\n  end'
    expect(repairMermaidSource(ok)).toBe(ok)
    await expect(mermaid.parse(ok)).resolves.toBeTruthy()
  })

  // 用户手机上实际踩到的第二种写法：标签里带括号和空格
  it('emoji id + 括号标签也能修好', async () => {
    const src = `graph TB
    subgraph 🦋["哈士奇 (PomeloZ 版)"]
        A["点输入框"]
        B["顶部白条"]
    end`
    await expect(mermaid.parse(src)).rejects.toThrow()
    const fixed = repairMermaidSource(src)
    expect(fixed).toContain('subgraph SG_pz1["哈士奇 (PomeloZ 版)"]')
    await expect(mermaid.parse(fixed)).resolves.toBeTruthy()
  })
})
