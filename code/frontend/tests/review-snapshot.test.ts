import { describe, expect, it } from 'vitest'
import { findingNeedsAction, reviewVersionKey, summarizeReview } from '../src/views/task-object/reviewSnapshot'
import { createFeedbackMail } from '../src/views/task-object/feedbackMail'
import { oldRuleResults, syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

describe('current persisted review projection (isolated synthetic fixture)', () => {
  it('正常通过和不适用不沿用旧待处置标记，真实硬矛盾仍保留', () => {
    for (const status of ['pass', 'not_applicable'] as const) {
      const finding = { ...syntheticFinding(status), requires_resolution: true }
      expect(findingNeedsAction(finding)).toBe(false)
      expect(findingNeedsAction({ ...finding, hard_rule_difference: true })).toBe(true)
      expect(findingNeedsAction({ ...finding, completion_blocked_reason: '真实硬边界' })).toBe(true)
    }
  })
  it('单轮减法：处置要求来自后端标记，不从四态结果额外推断', () => {
    const findings = ['fail', 'needs_review'].map(status => ({
      ...syntheticFinding(status as 'fail' | 'needs_review'), requires_resolution: false,
    }))
    expect(findings.some(findingNeedsAction)).toBe(false)
    const summary = summarizeReview(findings, true, true)
    expect(summary.pending).toBe(0)
    expect(summary.counts.fail).toBe(1)
    expect(summary.counts.needs_review).toBe(1)
    expect(findingNeedsAction({ ...findings[0], completion_blocked_reason: '隔离硬边界原因' })).toBe(true)
    expect(findingNeedsAction({ ...findings[1], requires_resolution: true })).toBe(true)
  })
  it('counts all four statuses and uses current fail=3 rather than raw fail=7', () => {
    const summary = summarizeReview(syntheticRun.findings, true, true)
    expect(summary.counts).toEqual({ pass: 4, fail: 3, not_applicable: 2, needs_review: 31 })
    expect(summary.label).toContain('4 项通过 · 3 项不通过 · 2 项不适用 · 31 项待核实')
    expect(summary.hint.message).toContain('3 项不通过')
    expect(summary.hint.message).not.toContain('7 项')
    const mail = createFeedbackMail({ code: 'SYNTHETIC', detail: null, results: oldRuleResults,
      reviewFindings: syntheticRun.findings, reviewVerified: true, reviewPending: summary.pending,
      comment: '', displayName: '合成审核员', language: 'zh', attachments: [] })
    expect(mail.body).toContain('当前理由 fail-0')
    expect(mail.body).toContain('当前理由 review-30')
    expect(mail.body).not.toContain('旧字段缺失')
    expect(mail.body).not.toContain('当前理由 pass-0')
    expect(mail.body).not.toContain('当前理由 na-0')
  })
  it.each([[false, true], [true, false]])('loaded=%s/current=%s never presents historical counts as current', (loaded, current) => {
    const summary = summarizeReview(syntheticRun.findings, loaded, current)
    expect(summary.available).toBe(false)
    expect(summary.counts.fail).toBe(0)
    expect(summary.hint.type).toBe('info')
    expect(summary.hint.message).toContain('不能据此认定通过')
  })
  it('empty results do not become approval and dispositions change the version', () => {
    expect(summarizeReview([], true, true).available).toBe(false)
    const updated = { ...syntheticRun, findings: [syntheticFinding('pass', 'changed')] }
    expect(reviewVersionKey(updated)).not.toBe(reviewVersionKey(syntheticRun))
  })
  it('keeps the backend evidence block visible even on an acknowledged finding', () => {
    const blocked = { ...syntheticFinding('pass'), completion_blocked_reason: '合成必需证据未核验',
      resolution: { action: 'acknowledge' as const, reason: '', actor_id: 1, actor_name: '合成审核员', recorded_at: 'synthetic' } }
    const summary = summarizeReview([blocked], true, true)
    expect(summary.pending).toBe(1)
    expect(summary.hint.type).toBe('error')
    const mail = createFeedbackMail({ code: 'SYNTHETIC', detail: null, results: [], reviewFindings: [blocked],
      reviewVerified: true, reviewPending: 1, comment: '', displayName: '合成审核员', language: 'zh', attachments: [] })
    expect(mail.body).toContain('合成必需证据未核验')
  })
})
