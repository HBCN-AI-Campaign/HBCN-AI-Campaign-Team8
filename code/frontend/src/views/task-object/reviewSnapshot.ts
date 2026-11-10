import type { BusinessReviewFinding, BusinessReviewRun } from '@/types'

export function findingNeedsAction(finding: BusinessReviewFinding): boolean {
  return Boolean('completion_blocked_reason' in finding && finding.completion_blocked_reason)
    || Boolean((finding.status === 'fail' || finding.status === 'needs_review'
      || finding.hard_rule_difference || finding.business_conflict || finding.resolution_review_required)
      && finding.requires_resolution && !finding.resolution)
}

export function reviewVersionKey(run: BusinessReviewRun): string {
  return JSON.stringify([run.run_id, run.input_hash, run.status, run.is_current, run.findings])
}

export function summarizeReview(findings: BusinessReviewFinding[], loaded: boolean, current: boolean) {
  const counts = { pass: 0, fail: 0, needs_review: 0, not_applicable: 0 }
  const available = loaded && current && findings.length > 0
  if (available) for (const finding of findings) counts[finding.status] += 1
  const pending = available ? findings.filter(findingNeedsAction).length : 0
  const label = !loaded ? '正在读取审核版本' : !available ? '尚无当前有效审核结论'
    : `当前审核：${counts.pass} 项通过 · ${counts.fail} 项不通过 · ${counts.not_applicable} 项不适用 · ${counts.needs_review} 项待核实`
  const hint: { type: 'info' | 'error' | 'success'; message: string } = !available
    ? { type: 'info', message: `${label}，请刷新审核状态；不能据此认定通过。` }
    : counts.fail > 0
      ? { type: 'error', message: `当前审核存在 ${counts.fail} 项不通过，${counts.needs_review} 项待核实；请结合本轮依据处理。` }
      : pending > 0
        ? { type: 'error', message: `当前审核仍有 ${pending} 项待处置，未核验前不能归档。` }
        : { type: 'success', message: '当前审核未发现未处置项；归档仍须通过后端校验。' }
  return { available, counts, pending, label, hint }
}
