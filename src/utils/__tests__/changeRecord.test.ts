import { describe, it, expect } from 'vitest'
import { parseLegacyChangeRecord, resolveEditSummary, stripChangeRecordText } from '@/utils/changeRecord'

describe('changeRecord', () => {
  it('旧版“没有改文件”文字块能被解析并从正文剥离', () => {
    const content = '下面是整体架构图。\n\n（本次改动记录：\n本次任务没有改文件。）'
    expect(stripChangeRecordText(content)).toBe('下面是整体架构图。')
    const rec = parseLegacyChangeRecord(content)
    expect(rec).toEqual({ changed: false, total_edits: 0, changed_lines: 0, files: [], blocked: [] })
  })

  it('旧版文件改动文字块能解析出路径和增删行数', () => {
    const content = [
      '已修复。',
      '',
      '（本次改动记录：',
      '共改 2 处，已有文件净变更 15 行：',
      '- C:\\proj\\a.py +12/-3',
      '- C:\\proj\\new.ts（新建） +20/-0',
      '）',
    ].join('\n')
    expect(stripChangeRecordText(content)).toBe('已修复。')
    const rec = parseLegacyChangeRecord(content)
    expect(rec?.changed).toBe(true)
    expect(rec?.total_edits).toBe(2)
    expect(rec?.changed_lines).toBe(15)
    expect(rec?.files).toEqual([
      { path: 'C:\\proj\\a.py', added: 12, removed: 3, existed: true },
      { path: 'C:\\proj\\new.ts', added: 20, removed: 0, existed: false },
    ])
  })

  it('结构化 editSummary 优先于正文解析', () => {
    const structured = { changed: true, files: [{ path: 'a.ts', added: 1, removed: 0, existed: true }] }
    expect(resolveEditSummary({ content: '（本次改动记录：\n本次任务没有改文件。）', editSummary: structured }))
      .toBe(structured)
  })
})