/** 「本次改动记录」状态框用的数据结构与旧消息兼容解析 */
export interface EditFileEntry {
  path: string
  added: number
  removed: number
  existed?: boolean
}

export interface EditSummary {
  changed: boolean
  total_edits?: number
  changed_lines?: number
  files?: EditFileEntry[]
  blocked?: string[]
}

/** 旧版回答正文末尾拼的「（本次改动记录：…）」文字块 */
const LEGACY_RE = /\n*（本次改动记录：\n([\s\S]*)）\s*$/

/** 去掉旧版回答正文里的改动记录文字（新消息后端不再拼进正文，这里兼容历史消息） */
export function stripChangeRecordText(content: string): string {
  if (!content) return ''
  return content.replace(LEGACY_RE, '').replace(/\s+$/, '')
}

/** 把旧版文字块解析成结构化记录；没有则返回 null */
export function parseLegacyChangeRecord(content: string): EditSummary | null {
  if (!content) return null
  const m = content.match(LEGACY_RE)
  if (!m) return null
  const body = m[1].trim()
  if (!body || body.includes('没有改文件')) {
    return { changed: false, total_edits: 0, changed_lines: 0, files: [], blocked: [] }
  }
  const files: EditFileEntry[] = []
  const blocked: string[] = []
  let totalEdits = 0
  let changedLines = 0
  for (const rawLine of body.split(/\r?\n/)) {
    const line = rawLine.trim()
    const head = line.match(/^共改\s*(\d+)\s*处.*?净变更\s*(\d+)\s*行/)
    if (head) {
      totalEdits = Number(head[1])
      changedLines = Number(head[2])
      continue
    }
    const f = line.match(/^-\s*(.+?)(（新建）)?\s*\+(\d+)\/-(\d+)\s*$/)
    if (f) {
      files.push({
        path: f[1].trim(),
        added: Number(f[3]),
        removed: Number(f[4]),
        existed: !f[2],
      })
      continue
    }
    if (line.startsWith('被锁定的文件：')) {
      blocked.push(...line.slice('被锁定的文件：'.length).split('、').map(s => s.trim()).filter(Boolean))
    }
  }
  return {
    changed: true,
    total_edits: totalEdits || files.length,
    changed_lines: changedLines,
    files,
    blocked,
  }
}

/** 优先用后端给的结构化 edit_summary，旧消息退回到文字块解析 */
export function resolveEditSummary(msg: { content?: string; editSummary?: EditSummary | null }): EditSummary | null {
  if (msg.editSummary) return msg.editSummary
  return parseLegacyChangeRecord(msg.content || '')
}