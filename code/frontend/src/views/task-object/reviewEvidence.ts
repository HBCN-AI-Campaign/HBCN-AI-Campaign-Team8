import type { FieldSource } from '@/types'

export type EvidenceDocument = { doc_code: string; pdf_file?: string | null }

export function reviewDisplayText(value: string): string {
  const text = value.replace(/(?:<|&lt;)br\s*\/?(?:>|&gt;)/gi, '\n')
    .replace(/(?:<|&lt;)\/?(?:strong|b|em|i)(?:>|&gt;)/gi, '')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
  let hasTable = false
  const plain = text.replace(/(?:<|&lt;)(\/?)(table|thead|tbody|tfoot|tr|td|th)\b[^>]*?(?:>|&gt;)/gi,
    (_, closing: string, tag: string) => {
      hasTable = true
      if (!closing) return ''
      return /^(td|th)$/i.test(tag) ? '\t' : '\n'
    })
  return hasTable ? plain.replace(/[ \t]*\n[ \t]*/g, '\n').replace(/\n{2,}/g, '\n').trim()
    .replace(/\t[ \t]*/g, ' | ') : plain
}

function evidenceRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}

// Business content is explicit; provenance and verification metadata stay on source.
function evidenceText(value: unknown, seen = new Set<object>()): string {
  if (value == null) return ''
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (typeof value !== 'object' || seen.has(value)) return ''
  seen.add(value)
  let text = ''
  if (Array.isArray(value)) {
    text = value.map(cell => evidenceText(cell, seen)).filter(cell => cell !== '').join('；')
  } else {
    const record = value as Record<string, unknown>
    const firstContent = (keys: string[]) => {
      for (const key of keys) {
        const cell = evidenceText(record[key], seen)
        if (cell !== '') return cell
      }
      return ''
    }
    const excerpt = firstContent(['text', 'quote', 'excerpt', 'content'])
    if (excerpt) text = excerpt
    else {
      const businessValue = firstContent(['value', 'working_value', 'display_value', 'normalized_value'])
      const label = firstContent(['label', 'field_label', 'field_name', 'name'])
      text = businessValue !== '' ? [label, businessValue].filter(cell => cell !== '').join('：')
        : firstContent(['rows', 'items', 'fields', 'values', 'evidence', 'evidence_refs']) || label
    }
  }
  seen.delete(value)
  return text
}

// Use coordinates recorded on this review, never coordinates from newer field extraction.
export function reviewEvidenceRows(value: unknown, documents: EvidenceDocument[] = []) {
  const rows = Array.isArray(value) ? value : value == null ? [] : [value]
  return rows.map(row => {
    const record = evidenceRecord(row)
    const rawSource = Array.isArray(row) ? row[3] : record?.source ?? record
    const sourceRecord = evidenceRecord(rawSource)
    const source: FieldSource | null = sourceRecord ? { ...sourceRecord } : null
    if (source && record?.verification_status === 'verified') {
      const quote = record?.text ?? record?.quote
      if (typeof quote === 'string') source.quote = quote
    }
    if (source && !source.pdf_file && source.doc_code) {
      const matches = documents.filter(doc => doc.doc_code === source!.doc_code)
      if (matches.length === 1) source.pdf_file = matches[0].pdf_file
    }
    const content = Array.isArray(row)
      ? row.slice(0, 3).map(cell => evidenceText(cell)).filter(cell => cell !== '').join('：')
      : evidenceText(row)
    const text = content || (source ? '原文引用' : '')
    const verification = record?.verification_status ?? sourceRecord?.verification_status
    const note = record?.verification_note ?? sourceRecord?.verification_note
    const sourceNote = verification === 'unknown'
      ? '原文引用尚未核验，请以原件为准；本引用不提供可靠定位。'
      : typeof note === 'string' ? note : ''
    const retrieval = verification === 'verified' ? evidenceRecord(record?.retrieval_source) : null
    return { text: reviewDisplayText(text), source, sourceNote, retrieval }
  }).filter(row => row.text || row.source?.doc_code || row.source?.pdf_file)
}

export function validReviewLocation(source?: FieldSource | null): boolean {
  const box = source?.bbox
  return Boolean(source?.pdf_file && Number.isInteger(source.page) && source.page! > 0
    && Array.isArray(box) && box.length === 4
    && box.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
    && box[2] > box[0] && box[3] > box[1])
}
