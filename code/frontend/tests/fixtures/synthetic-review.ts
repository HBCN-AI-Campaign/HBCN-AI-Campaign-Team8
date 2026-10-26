import type { BusinessReviewFinding, BusinessReviewRun, CheckResult } from '../../src/types'

// Isolated synthetic fixture: mirrors only the reported 4/3/2/31 distribution, no business documents.
export function syntheticFinding(status: BusinessReviewFinding['status'], id: string = status): BusinessReviewFinding {
  return { finding_id: id, rule_id: id, rule_name: `合成规则 ${id}`, tier: 'C1', dimension: 'A', status,
    raw_status: status, requires_resolution: status === 'fail' || status === 'needs_review',
    why: `当前依据 ${id}`, reason: `当前理由 ${id}`, suggestion: `当前处理 ${id}`, evidence: [] }
}
export const syntheticRun: BusinessReviewRun = {
  run_id: 45, task_code: 'SYNTHETIC', status: 'needs_review', is_current: true, input_hash: 'synthetic-v45',
  findings: [
    ...Array.from({ length: 4 }, (_, i) => syntheticFinding('pass', `pass-${i}`)),
    ...Array.from({ length: 3 }, (_, i) => syntheticFinding('fail', `fail-${i}`)),
    ...Array.from({ length: 2 }, (_, i) => syntheticFinding('not_applicable', `na-${i}`)),
    ...Array.from({ length: 31 }, (_, i) => syntheticFinding('needs_review', `review-${i}`)),
  ], decision_model: { status: 'completed', threshold: .9, executed_nodes: 39 }, advisories: {},
}
export const oldRuleResults: CheckResult[] = Array.from({ length: 7 }, (_, i) => ({
  rule_id: `old-${i}`, rule_name: `原规则 ${i}`, dimension: 'A', status: 'fail',
  why: `旧字段缺失 ${i}`, suggestion: '旧建议', detail: [],
}))
