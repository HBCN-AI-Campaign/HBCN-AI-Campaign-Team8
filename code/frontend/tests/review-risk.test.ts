import { describe, expect, it } from 'vitest'
import type { BusinessReviewFinding, CheckResult } from '@/types'
import { countRisks, findingRisk, findingsForScopeWithChecks, findingsForRisk, findingsForScope, highestRisk } from '@/views/task-object/reviewRisk'

function finding(overrides: Partial<BusinessReviewFinding> = {}): BusinessReviewFinding {
  return {
    finding_id: 'f-1', tier: 'sdk', rule_id: 'R01', rule_name: '金额核对', dimension: 'amount',
    status: 'needs_review', raw_status: 'needs_review', requires_resolution: false,
    why: '', suggestion: '', evidence: [], risk_level: null, related_fields: [], ...overrides,
  }
}

describe('review risk projection', () => {
  it('reads persisted AI risks independently of the business conclusion', () => {
    expect(highestRisk([finding({ status: 'pass', risk_level: 'low' }), finding({ status: 'fail', finding_id: 'f-2', risk_level: 'high' }),
      finding({ finding_id: 'f-3', risk_level: null })])).toBe('high')
    expect(highestRisk([finding({ risk_level: null })])).toBeNull()
    expect(findingRisk(finding({ status: 'not_applicable', risk_level: 'high' }))).toBeNull()
  })

  it('preserves AI risk after an exception disposition and counts missing risks separately', () => {
    const items = [finding({ risk_level: 'high', status: 'pass', requires_resolution: true }),
      finding({ finding_id: 'f-2', risk_level: 'medium', status: 'fail', resolution: {
        action: 'approve_exception', reason: 'accepted', actor_id: 1, actor_name: 'reviewer', recorded_at: '',
      } }), finding({ finding_id: 'f-3', risk_level: null })]
    expect(countRisks(items)).toEqual({ high: 1, medium: 1, low: 0, unrated: 1, not_applicable: 0 })
    expect(findingsForRisk(items, 'high', true).map(item => item.finding_id)).toEqual(['f-1'])
    expect(findingsForRisk(items, 'medium', true).map(item => item.finding_id)).toEqual(['f-2'])
    expect(findingsForRisk(items, 'unrated', true).map(item => item.finding_id)).toEqual(['f-3'])
    expect(findingsForRisk(items, 'medium', false)).toEqual([])
    expect(findingsForRisk(items, 'unrated', false).map(item => item.finding_id)).toEqual(['f-1', 'f-2', 'f-3'])
  })

  it.each(['pass', 'fail', 'needs_review'] as const)('keeps all actual risk levels and missing risk for %s', status => {
    for (const risk of ['high', 'medium', 'low'] as const) {
      expect(findingRisk(finding({ status, risk_level: risk }))).toBe(risk)
    }
    expect(findingRisk(finding({ status, risk_level: null }))).toBeNull()
    expect(findingRisk(finding({ status, risk_level: undefined }))).toBeNull()
    expect(findingRisk(finding({ status, risk_level: 'critical' as never }))).toBeNull()
  })

  it('uses only exact validated fields for field scope and combines with material scope', () => {
    const exact = finding({ related_fields: [{ doc_id: 10, field_key: 'amount' }] })
    const sibling = finding({ finding_id: 'f-2', related_fields: [{ doc_id: 10, field_key: 'currency' }] })
    const other = finding({ finding_id: 'f-3', related_fields: [{ doc_id: 11, field_key: 'amount' }] })
    const legacyEvidence = finding({ finding_id: 'f-4', evidence: [{ source: { doc_id: 10, field_key: 'amount' } }] })
    expect(findingsForScope([exact, sibling, other, legacyEvidence], { docId: 10 })
      .map(item => item.finding_id)).toEqual(['f-1', 'f-2', 'f-4'])
    expect(findingsForScope([exact, sibling, other, legacyEvidence], { docId: 10, fieldKey: 'amount' })
      .map(item => item.finding_id)).toEqual(['f-1', 'f-4'])
  })
})

// Explicit instance identities, not type labels, connect original checks to findings.
describe('risk validity and exact check bridge', () => {
  it('does not turn AI execution failures or diagnostics into business risk', () => {
    const failed = finding({ risk_level: 'high', c1_review: { status: 'needs_review', service_error: 'glm_review_failed' } })
    const invalid = finding({ tier: 'parse_quality', risk_level: 'critical' as never })
    expect(findingRisk(failed)).toBeNull()
    expect(findingRisk(invalid)).toBeNull()
    expect(highestRisk([failed, invalid])).toBeNull()
    expect(countRisks([failed, invalid])).toEqual({ high: 0, medium: 0, low: 0, unrated: 2, not_applicable: 0 })
    expect(findingsForRisk([failed, invalid], 'high', true)).toEqual([])
    expect(findingsForRisk([failed, invalid], 'unrated', true)).toHaveLength(2)
  })
  it('keeps business risk projection safe when legacy findings omit rule_id', () => {
    const legacy = { tier: 'sdk', status: 'pass', risk_level: 'low' } as BusinessReviewFinding
    expect(findingRisk(legacy)).toBe('low')
  })
  it('does not connect same-type documents or join separate document and field references', () => {
    const item = finding({ rule_id: 'B', risk_level: 'high' })
    const check = { rule_id: 'B', doc1_type: 'payment', doc2_type: 'payment',
      detail: [['B amount', '1', null, { doc_id: 22, field_key: 'amount' }]] } as CheckResult
    expect(findingsForScopeWithChecks([item], [check], { docId: 21 })).toEqual([])
    expect(findingsForScopeWithChecks([item], [check], { docId: 22, fieldKey: 'amount' })).toEqual([item])
    expect(findingsForScopeWithChecks([item], [check], { docId: 22, fieldKey: 'currency' })).toEqual([])
    const split = { ...check, detail: [[{ doc_id: 21 }, { doc_id: 22, field_key: 'amount' }]] } as CheckResult
    expect(findingsForScopeWithChecks([item], [split], { docId: 21, fieldKey: 'amount' })).toEqual([])
    expect(findingsForScopeWithChecks([item], [split], { docId: 21 })).toEqual([item])
  })
  it('unions partial related fields, original evidence and exact rule check sources', () => {
    const item = finding({ related_fields: [{ doc_id: 22, field_key: 'currency' }],
      evidence: [{ doc_id: 21, field_key: 'amount' }] })
    expect(findingsForScopeWithChecks([item], [], { docId: 21, fieldKey: 'amount' })).toEqual([item])
    expect(findingsForScopeWithChecks([item], [], { docId: 22, fieldKey: 'amount' })).toEqual([])
  })
})

describe('shared rule instance isolation', () => {
  const check = (docId: number) => ({ rule_id: 'SHARED', detail: [[{ doc_id: docId, field_key: 'amount' }]] } as CheckResult)
  const a = finding({ finding_id: 'A', rule_id: 'SHARED', status: 'pass', risk_level: 'low',
    related_fields: [{ doc_id: 21, field_key: 'amount' }] })
  const b = finding({ finding_id: 'B', rule_id: 'SHARED', status: 'fail', risk_level: 'high',
    related_fields: [{ doc_id: 22, field_key: 'amount' }] })
  const scope = { docId: 21, fieldKey: 'amount' }
  it('excludes same-rule payment B and its high risk from payment A', () => {
    const scoped = findingsForScopeWithChecks([a, b], [check(21)], scope)
    expect(scoped).toEqual([a])
    expect(highestRisk(scoped)).toBe('low')
    expect(findingsForScopeWithChecks([a, b], [check(21)], { docId: 21 })).toEqual([a])
  })
  it('does not let an unreferenced sibling claim a shared-rule check', () => {
    const legacyB = { ...b, related_fields: [] }
    expect(findingsForScopeWithChecks([a, legacyB], [check(21)], scope)).toEqual([a])
    expect(findingsForScopeWithChecks([legacyB, a], [check(21)], scope)).toEqual([a])
    expect(findingsForScopeWithChecks([a, legacyB], [check(22)], { docId: 22, fieldKey: 'amount' })).toEqual([])
  })
  it('preserves unique legacy bridging and rejects ambiguous multiple checks', () => {
    const legacy = { ...a, related_fields: [] }
    expect(findingsForScopeWithChecks([legacy], [check(21)], scope)).toEqual([legacy])
    expect(findingsForScopeWithChecks([legacy], [check(21), check(22)], scope)).toEqual([])
    expect(findingsForScopeWithChecks([legacy], [check(21)], { docId: 21, fieldKey: 'currency' })).toEqual([])
  })
  it('retains exact evidence and original rule sources independently of risk and disposition', () => {
    const evidenceB = { ...b, related_fields: [], evidence_refs: [{ source: { doc_id: 22, field_key: 'amount' } }],
      c1_review: { status: 'needs_review' as const, service_error: 'glm_review_failed' } }
    const original = { ...b, finding_id: 'C', related_fields: [], rule_result_before_c1: { doc_id: 23, field_key: 'amount' } }
    const items = [a, evidenceB, original]
    expect(findingsForScopeWithChecks(items, [check(21)], { docId: 22, fieldKey: 'amount' })).toEqual([evidenceB])
    expect(findingsForScopeWithChecks(items, [check(21)], { docId: 23, fieldKey: 'amount' })).toEqual([original])
    expect(highestRisk(findingsForScopeWithChecks(items, [check(21)], { docId: 22 }))).toBeNull()
    expect(findingRisk({ ...a, status: 'pass', resolution: {
      action: 'acknowledge', reason: '', actor_id: 1, actor_name: 'test', recorded_at: '',
    } })).toBe('low')
  })
})
