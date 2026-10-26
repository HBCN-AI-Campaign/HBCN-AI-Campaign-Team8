import type { FieldSource } from '@/types'

export type EvidenceDocument = { doc_code: string; pdf_file?: string | null }

// Use coordinates recorded on this review, never coordinates from newer field extraction.
export function reviewEvidenceRows(value: unknown, documents: EvidenceDocument[] = []) {
  if (!Array.isArray(value)) return value == null ? [] : [{ text: String(value), source: null }]
  return value.map(row => {
    const record = row && typeof row === 'object' && !Array.isArray(row) ? row as Record<string, unknown> : null
    const rawSource = Array.isArray(row) ? row[3] : record?.source ?? record
    let source: FieldSource | null = rawSource && typeof rawSource === 'object' ? { ...rawSource } : null
    if (source && !source.pdf_file && source.doc_code) {
      const matches = documents.filter(doc => doc.doc_code === source!.doc_code)
      if (matches.length === 1) source.pdf_file = matches[0].pdf_file
    }
    const text = Array.isArray(row)
      ? row.slice(0, 3).filter(cell => cell != null && cell !== '' && typeof cell !== 'object').join('：')
      : record ? Object.entries(record)
        .filter(([key, cell]) => !['page', 'bbox', 'pdf_file'].includes(key) && (cell == null || typeof cell !== 'object'))
        .map(([key, cell]) => `${key}：${String(cell ?? '')}`).join('；') : String(row ?? '')
    return { text, source }
  }).filter(row => row.text || row.source?.doc_code || row.source?.pdf_file)
}

export function validReviewLocation(source?: FieldSource | null): boolean {
  const box = source?.bbox
  return Boolean(source?.pdf_file && Number.isInteger(source.page) && source.page! > 0
    && Array.isArray(box) && box.length === 4
    && box.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
    && box[2] > box[0] && box[3] > box[1])
}
