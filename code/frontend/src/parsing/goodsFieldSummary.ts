import type { DocumentOut } from '@/types'

/** Current values only: an explicit empty working value must not revive old machine rows. */
export function currentDocumentField(doc: DocumentOut, key: string): unknown {
  const decision = doc.field_decisions?.[key]
  for (const property of ['working_value', 'effective_value', 'value'] as const) {
    if (decision && Object.prototype.hasOwnProperty.call(decision, property)) return decision[property]
  }
  if (Object.prototype.hasOwnProperty.call(doc.fields ?? {}, key)) return doc.fields[key]
  const audit = (doc.fields?._parsing_current ?? doc.fields?._parsing)?.fields?.[key]
  for (const property of ['final_value', 'effective_value', 'value']) {
    if (audit && Object.prototype.hasOwnProperty.call(audit, property)) return audit[property]
  }
  if (audit?.machine && Object.prototype.hasOwnProperty.call(audit.machine, 'effective_value')) return audit.machine.effective_value
  return audit?.machine?.value
}

const columns: Record<string, string[]> = {
  unit_price: ['unit_price'], quantity: ['quantity'],
  quantity_unit: ['unit', 'quantity_unit'], price_unit: ['price_unit'],
}
const hasValue = (value: unknown) => (typeof value === 'string' && value.trim() !== '') || typeof value === 'number'

function statusFor(doc: DocumentOut, key: string): string | undefined {
  const audit = (doc.fields?._parsing_current ?? doc.fields?._parsing)?.fields?.[key]
  return doc.field_decisions?.[key]?.verification_status ?? doc.verification_statuses?.[key]
    ?? audit?.verification_status ?? audit?.status ?? audit?.machine?.verification_status ?? audit?.machine?.status
}

/** A reading hint, never a replacement scalar or an audit/verification result. */
export function goodsFieldSummary(doc: DocumentOut, key: string, value: unknown, status?: string) {
  const keys = columns[key]
  if (!keys || (value != null && value !== '' && !(typeof value === 'string' && !value.trim()))) return null
  const savedStatus = status ?? statusFor(doc, key)
  if (savedStatus === 'absent_in_source' || savedStatus === 'masked_in_source') return null
  const lineStatus = statusFor(doc, 'line_items')
  if (lineStatus === 'absent_in_source' || lineStatus === 'masked_in_source') return null
  const rows = currentDocumentField(doc, 'line_items')
  if (!Array.isArray(rows) || !rows.length) return null
  const count = rows.filter(row => row && typeof row === 'object' && keys.some(column => hasValue(row[column]))).length
  if (!count) return null
  const partial = count < rows.length
  return {
    partial,
    text: partial ? `部分识别（${count}/${rows.length}项），见货物明细`
      : rows.length > 1 ? '多项，见货物明细' : '已识别，见货物明细',
  }
}
