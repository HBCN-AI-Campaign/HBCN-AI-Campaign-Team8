import { describe, expect, it } from 'vitest'
import type { CheckResult } from '@/types'
import { NUMBERED_RULE_IDS, countRuleBaseRisks, highestRuleBaseRisk, ruleBaseRisk, ruleIdsForScope } from '@/views/task-object/ruleBaseRisk'
import { findingRisk } from '@/views/task-object/reviewRisk'
import { syntheticFinding } from './fixtures/synthetic-review'

describe('rule baseline remains separate from actual AI findings', () => {
  it('covers 86 details and does not invent an actual rating', () => {
    expect(new Set(NUMBERED_RULE_IDS).size).toBe(86)
    expect(countRuleBaseRisks(NUMBERED_RULE_IDS)).toEqual({ high: 15, medium: 63, low: 8 })
    expect(ruleBaseRisk('R08S02')).toBe('high')
    expect(ruleBaseRisk('R31S03')).toBe('medium')
    expect(ruleBaseRisk('PARSING_READY')).toBeNull()
    expect(findingRisk({ ...syntheticFinding('needs_review'), rule_id: 'R13S01', risk_level: 'high' })).toBe('high')
    expect(findingRisk({ ...syntheticFinding('needs_review'), rule_id: 'R08S02', risk_level: null })).toBeNull()
  })
  it('only connects a field baseline through its exact material and field source', () => {
    const check = { rule_id: 'R08S02', detail: [['amount', 10, '', { doc_id: 22, field_key: 'amount' }]] } as CheckResult
    expect(ruleIdsForScope([check], { docId: 21, fieldKey: 'amount' })).toEqual([])
    expect(ruleIdsForScope([check], { docId: 22, fieldKey: 'currency' })).toEqual([])
    expect(highestRuleBaseRisk(ruleIdsForScope([check], { docId: 22, fieldKey: 'amount' }))).toBe('high')
  })
})
