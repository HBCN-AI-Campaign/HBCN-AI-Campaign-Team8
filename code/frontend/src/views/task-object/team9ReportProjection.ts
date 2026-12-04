import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut } from '@/types'
import { isParsingDiagnostic, aiExecutionError, currentRuleConfiguration } from './reviewRisk'
import ruleTargets from './team9RuleTargets.json'
export type ReportStatus = 'issue' | 'pending' | 'incomplete' | 'complete'
export type ReportRow = { finding: BusinessReviewFinding; status: ReportStatus }
export type ReportBucket = { key: string; label: string; documentIds: number[]; rows: ReportRow[] }
export type ReportProjection = { available: boolean; groups: ReportBucket[]; counts: Record<ReportStatus, number>; note: string }

/** Classify saved execution and finding states, independently from risk and disposition. */
export function reportStatus(finding: BusinessReviewFinding): ReportStatus {
 const config = currentRuleConfiguration(finding)
 if (isParsingDiagnostic(finding) || config?.enabled === false || config?.pending_review || finding.pending_review || aiExecutionError(finding)) return 'incomplete'
 if (finding.status === 'fail') return 'issue'
 const saved = finding as BusinessReviewFinding & { automation_blocked?: unknown }
 if (finding.completion_blocked_reason || saved.automation_blocked || finding.hard_rule_difference || finding.resolution_review_required) return 'incomplete'
 if (finding.status === 'pass' || finding.status === 'not_applicable') return 'complete'
 return 'pending'
}

/** One row per actual finding; no text-based merging or inferred material ownership. */
export function projectTeam9Report(review: BusinessReviewRun | null, _documents: DocumentOut[], _typeLabel: (type: string) => string): ReportProjection {
 const findings = review?.findings ?? [], groups = new Map<string, ReportBucket>()
 const counts: Record<ReportStatus, number> = { issue: 0, pending: 0, incomplete: 0, complete: 0 }
 for (const finding of findings) {
  // This index contains only targets from the exact imported revision hash, never evidence dependencies.
  const revision = finding.rule_revision
  const keyParts = revision && [revision.rule_set_id, finding.rule_id, revision.version, revision.content_hash]
  const indexKey = keyParts && revision?.rule_id === finding.rule_id && keyParts.every(value => value != null && value !== '')
    ? keyParts.join('|') : ''
  const target = (ruleTargets as Record<string, {id: string; taxonomyId: string; label: string}>)[indexKey]
  const key = target ? `material:${target.taxonomyId}` : 'unassigned'
  let group=groups.get(key)
  if (!group) { group={key,label:target?.label ?? '材料未明确／全案',documentIds:[],rows:[]};groups.set(key,group) }
  const status: ReportStatus = review?.is_current === false ? 'incomplete' : reportStatus(finding);counts[status]++;group.rows.push({finding,status})
 }
 return {available: !!review && review.run_id != null,groups:[...groups.values()],counts,
  note: review?.is_current === false ? '材料已变化，本轮结果已过期，所有检查需更新。' : '按本轮已保存的检查状态统计；待核不等同人工判断，人工处置不改变原审核结论。'}
}

