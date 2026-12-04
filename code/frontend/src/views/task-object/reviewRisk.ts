import type { BusinessReviewFinding, CheckResult } from '@/types'

export type RiskLevel = 'high' | 'medium' | 'low'
export type RiskFilter = 'all' | RiskLevel | 'not_applicable' | 'unrated'

export const riskRank: Record<RiskLevel, number> = { high: 3, medium: 2, low: 1 }
export const riskLabels: Record<RiskLevel, string> = { high: '高风险', medium: '中风险', low: '低风险' }

export function currentRuleConfiguration(finding: BusinessReviewFinding) {
  return (finding as BusinessReviewFinding & { current_rule_configuration?: {
    enabled?: boolean; version?: number; applied?: boolean; pending_review?: boolean; notice?: string
  } }).current_rule_configuration
}

export function isParsingDiagnostic(finding: Pick<BusinessReviewFinding, 'tier' | 'rule_id'>): boolean {
  return finding.tier === 'parse_quality' || finding.rule_id === 'PARSING_READY' || finding.rule_id?.startsWith('OCR_') === true
}

export function validRisk(value: unknown): value is RiskLevel {
  return value === 'high' || value === 'medium' || value === 'low'
}

export function aiExecutionError(finding: BusinessReviewFinding): string | undefined {
  if (currentRuleConfiguration(finding)?.enabled === false) return undefined
  const error = finding.c1_review?.service_error
  return typeof error === 'string' && error.length > 0 ? error : undefined
}

export function findingRisk(finding: BusinessReviewFinding): RiskLevel | null {
  if (currentRuleConfiguration(finding)?.enabled === false) return null
  if (aiExecutionError(finding) || isParsingDiagnostic(finding) || finding.status === 'not_applicable') return null
  return validRisk(finding.risk_level) ? finding.risk_level : null
}

export function findingNotApplicable(finding: BusinessReviewFinding): boolean {
  if (currentRuleConfiguration(finding)?.enabled === false) return false
  return !aiExecutionError(finding) && !isParsingDiagnostic(finding) && finding.status === 'not_applicable'
}

export function highestRisk(findings: BusinessReviewFinding[]): RiskLevel | null {
  return findings.map(findingRisk).filter(validRisk)
    .sort((left, right) => riskRank[right] - riskRank[left])[0] ?? null
}

function evidenceReferencesDocument(value: unknown, docId: number, seen = new Set<object>()): boolean {
  if (!value || typeof value !== 'object' || seen.has(value)) return false
  seen.add(value)
  if (Array.isArray(value)) return value.some(item => evidenceReferencesDocument(item, docId, seen))
  const record = value as Record<string, unknown>
  return record.doc_id === docId
    || Object.values(record).some(item => evidenceReferencesDocument(item, docId, seen))
}

function evidenceReferencesField(value: unknown, docId: number, fieldKey: string, seen = new Set<object>()): boolean {
  if (!value || typeof value !== 'object' || seen.has(value)) return false
  seen.add(value)
  if (Array.isArray(value)) return value.some(item => evidenceReferencesField(item, docId, fieldKey, seen))
  const record = value as Record<string, unknown>
  return record.doc_id === docId && record.field_key === fieldKey
    || Object.values(record).some(item => evidenceReferencesField(item, docId, fieldKey, seen))
}

export function findingReferencesDocument(finding: BusinessReviewFinding, docId: number): boolean {
  return finding.document_ids?.includes(docId)
    || finding.subject_scope?.document_ids?.includes(docId)
    || finding.related_fields?.some(field => field.doc_id === docId)
    || evidenceReferencesDocument(finding.evidence, docId)
    || evidenceReferencesDocument(finding.evidence_refs, docId)
}

export function findingReferencesField(finding: BusinessReviewFinding, docId: number, fieldKey: string): boolean {
  return finding.related_fields?.some(field => field.doc_id === docId && field.field_key === fieldKey)
    || evidenceReferencesField(finding.evidence, docId, fieldKey)
    || evidenceReferencesField(finding.evidence_refs, docId, fieldKey)
}

export function findingsForScope(
  findings: BusinessReviewFinding[],
  scope: { docId?: number; fieldKey?: string },
): BusinessReviewFinding[] {
  if (scope.docId == null) return findings
  if (scope.fieldKey != null) return findings.filter(item => findingReferencesField(item, scope.docId!, scope.fieldKey!))
  return findings.filter(item => findingReferencesDocument(item, scope.docId!))
}

/** Checks must belong to this review's input version. Document types are never identity. */
export function findingsForScopeWithChecks(
  findings: BusinessReviewFinding[],
  checks: CheckResult[],
  scope: { docId?: number; fieldKey?: string },
): BusinessReviewFinding[] {
  if (scope.docId == null) return findings
  const matches = (value: unknown) => scope.fieldKey == null
    ? evidenceReferencesDocument(value, scope.docId!)
    : evidenceReferencesField(value, scope.docId!, scope.fieldKey)
  const findingCounts = new Map<string, number>()
  const checkCounts = new Map<string, number>()
  for (const finding of findings) findingCounts.set(finding.rule_id, (findingCounts.get(finding.rule_id) ?? 0) + 1)
  for (const check of checks) checkCounts.set(check.rule_id, (checkCounts.get(check.rule_id) ?? 0) + 1)
  // Rule IDs do not identify material instances. Only unique legacy pairs bridge.
  const ruleIds = new Set(checks.filter(check => matches(check.detail)
    && findingCounts.get(check.rule_id) === 1 && checkCounts.get(check.rule_id) === 1)
    .map(check => check.rule_id))
  return findings.filter(finding => findingsForScope([finding], scope).length > 0
    || matches(finding.rule_result_before_c1) || ruleIds.has(finding.rule_id))
}

export function findingsForRisk(
  findings: BusinessReviewFinding[],
  filter: RiskFilter,
  current: boolean,
): BusinessReviewFinding[] {
  if (filter === 'all') return findings
  if (!current) return filter === 'unrated' ? findings : []
  return findings.filter(finding => currentRuleConfiguration(finding)?.enabled !== false).filter(finding => filter === 'unrated'
    ? findingRisk(finding) === null && !findingNotApplicable(finding)
    : filter === 'not_applicable' ? findingNotApplicable(finding)
    : findingRisk(finding) === filter)
}

export function countRisks(findings: BusinessReviewFinding[]): Record<RiskLevel | 'unrated' | 'not_applicable', number> {
  const counts: Record<RiskLevel | 'unrated' | 'not_applicable', number> = { high: 0, medium: 0, low: 0, unrated: 0, not_applicable: 0 }
  for (const finding of findings) {
    if (finding.rule_id === 'PARSING_READY' || currentRuleConfiguration(finding)?.enabled === false) continue
    counts[findingNotApplicable(finding) ? 'not_applicable' : findingRisk(finding) ?? 'unrated'] += 1
  }
  return counts
}
