import type { CheckResult, FieldSource } from '@/types'
import type { RiskLevel } from './reviewRisk'
import catalog from '../../../../../database/material/rule_risk_baseline.json'

// Rule baseline ranks the consequence of a material breach; it is not an AI finding.
const baseline = new Map<string, RiskLevel>((['high', 'medium', 'low'] as const)
  .flatMap(level => catalog.levels[level].rule_ids.map(ruleId => [ruleId, level] as [string, RiskLevel])))
export const NUMBERED_RULE_IDS = [...baseline.keys()]

export function ruleBaseRisk(ruleId: string): RiskLevel | null {
  return baseline.get(ruleId) ?? null
}

function checkSource(check: CheckResult, docId: number, fieldKey?: string): boolean {
  return check.detail.some(row => {
    const source = row[3] as FieldSource | undefined
    return source?.doc_id === docId && (fieldKey == null || source.field_key === fieldKey)
  })
}

export function ruleIdsForScope(
  checks: CheckResult[],
  scope: { docId?: number; fieldKey?: string },
): string[] {
  if (scope.docId == null) return checks.map(check => check.rule_id)
  return checks.filter(check => checkSource(check, scope.docId!, scope.fieldKey)).map(check => check.rule_id)
}

export function highestRuleBaseRisk(ruleIds: string[]): RiskLevel | null {
  const ranks: Record<RiskLevel, number> = { high: 3, medium: 2, low: 1 }
  return ruleIds.map(ruleBaseRisk).filter((risk): risk is RiskLevel => risk != null)
    .sort((left, right) => ranks[right] - ranks[left])[0] ?? null
}

export function countRuleBaseRisks(ruleIds: string[]): Record<RiskLevel, number> {
  const counts: Record<RiskLevel, number> = { high: 0, medium: 0, low: 0 }
  for (const ruleId of new Set(ruleIds)) {
    const risk = ruleBaseRisk(ruleId)
    if (risk) counts[risk] += 1
  }
  return counts
}
