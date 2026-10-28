import type { AbsenceKind, ParsedField } from '@/types'

// Why an unresolved field has no value. "原件未见此字段" must never stand in for
// "本页没读出来": a reader acts differently on each.
const absenceLabel: Record<AbsenceKind, string> = {
  not_present: '原件未见此字段',
  low_ocr_score: '识别分数偏低，需看原图',
  obscured: '原件遮挡或标记不明',
  ocr_unreadable: '本页未能识别，不能判定原件有无',
  visual_unverified: '未通过像素复核',
  unknown: '证据不足，无法判定',
}

// Compare editable JSON values without converting precise numbers or treating object key order as a change.
function sameValue(left: unknown, right: unknown): boolean {
  if (left === right) return true
  if (left == null || right == null || typeof left !== 'object' || typeof right !== 'object') return false
  if (Array.isArray(left) || Array.isArray(right)) return Array.isArray(left) && Array.isArray(right) &&
    left.length === right.length && left.every((value, i) => sameValue(value, right[i]))
  const a = left as Record<string, unknown>, b = right as Record<string, unknown>
  return Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(key => Object.prototype.hasOwnProperty.call(b, key) && sameValue(a[key], b[key]))
}

/** UI guidance only. The server verifies values, provenance and confirmation independently. */
export function fieldReview(field: ParsedField, machine: ParsedField = field) {
  const edited = !sameValue(field.value, machine.value)
  const explained = !!field.confirmation_reason?.trim() && field.value != null && field.value !== ''
  // 基础字段按规则直接采信的值：状态已是 accepted，但不是人工确认，标注出来便于抽查。
  const autoAdopted = field.status === 'accepted' && field.adoption_basis === 'auto_basic_field'
  const blocked = false // Optional explanations never prevent saving a working value.
  const pending = !explained && field.status !== 'accepted' &&
    (!!field.required || field.status === 'needs_review' || field.status === 'conflict')
  const absence = field.status !== 'accepted' && field.status !== 'conflict' && field.absence_kind
    ? absenceLabel[field.absence_kind] : null
  const label = explained ? '核实说明已填写' : edited ? '已更正（说明可空，保存留痕）' :
    field.status === 'accepted' ? (autoAdopted ? '已自动采信（可修改）' : '已识别') : field.status === 'conflict' ? '候选冲突' :
      absence ?? (field.status === 'missing' ? '未识别到' : '待核实')
  const color = explained ? 'processing' : field.status === 'accepted' && !edited ? 'success' : 'warning'
  return { edited, blocked, pending, label, color }
}
