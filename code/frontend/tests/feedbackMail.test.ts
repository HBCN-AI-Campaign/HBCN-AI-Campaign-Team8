import { describe, expect, it } from 'vitest'
import { createFeedbackMail, mailEml } from '../src/views/task-object/feedbackMail'
import type { BusinessReviewFinding, BusinessReviewVersion, CheckResult, DocumentOut, TaskDetail } from '../src/types'
import { syntheticFinding } from './fixtures/synthetic-review'

const base = { code: 'UI-TEST', detail: null, results: [], reviewPending: 0,
  reviewFindings: [], reviewVerified: false, comment: '', displayName: '审核人',
  language: 'en' as const, attachments: [] }
const draft = (findings: BusinessReviewFinding[], extra: Partial<Parameters<typeof createFeedbackMail>[0]> = {}) =>
  createFeedbackMail({ ...base, reviewVerified: true, reviewFindings: findings, ...extra })
const resolved = { action: 'acknowledge' as const, actor_id: 1, actor_name: 'Reviewer', reason: '', recorded_at: '2026-11-03' }
const decode = (text: string) => new TextDecoder().decode(Uint8Array.from(atob(text), c => c.charCodeAt(0)))
const count = (text: string, value: string) => text.split(value).length - 1
function traced(status: string, reason: string, rule_id = 'R17S01'): BusinessReviewFinding {
  return { ...syntheticFinding('needs_review'), rule_id, suggestion: 'OLD_CUSTOMER_REQUEST',
    c1_review: { status: 'needs_review', reason: 'Internal evidence check', trace: [
      { operation: 'rule_review', analysis_issue: 'unsupported_evidence', original_result: { status, reason } },
    ] } }
}

describe('feedback mail draft boundaries', () => {
  it('captures the server version, keeps it through edits, and exports the same identity', () => {
    const binding: BusinessReviewVersion = { schema: 'business-review-version/1', status: 'recorded',
      task_code: base.code, run_id: 6, input_hash: 'a'.repeat(64), rule_snapshot_status: 'recorded',
      rule_snapshot_hash: 'b'.repeat(64), binding_hash: 'c'.repeat(64) }
    const original = { ...binding }
    const mail = draft([syntheticFinding('needs_review')], { reviewVersion: binding })
    binding.run_id = 7
    binding.binding_hash = 'd'.repeat(64)
    const edited = { ...mail, body: 'Edited by reviewer' }
    expect(edited.reviewVersion).toEqual(original)
    const [headers, content] = mailEml(edited).split('\r\n\r\n')
    expect(headers).toContain('X-HBCN-Review-Run: 6\r\n')
    expect(headers).toContain(`X-HBCN-Review-Input-Hash: ${original.input_hash}`)
    expect(headers).toContain(`X-HBCN-Review-Rule-Snapshot-Hash: ${original.rule_snapshot_hash}`)
    expect(headers).toContain(`X-HBCN-Review-Binding-Hash: ${original.binding_hash}`)
    expect(headers).toContain('X-Unsent: 1')
    expect(decode(content.replace(/\s/g, ''))).toBe(edited.body)
  })
  it('marks missing version fields unknown and does not invent a legacy rule snapshot', () => {
    const unknown = mailEml(draft([syntheticFinding('needs_review')]))
    expect(unknown).toContain('X-HBCN-Review-Status: unknown')
    expect(unknown).toContain('X-HBCN-Review-Binding-Hash: unknown')
    const legacy: BusinessReviewVersion = { schema: 'business-review-version/1', status: 'recorded',
      task_code: base.code, run_id: 6, input_hash: 'a'.repeat(64), rule_snapshot_status: 'not_recorded',
      rule_snapshot_hash: null, binding_hash: 'c'.repeat(64) }
    const eml = mailEml(draft([], { reviewVersion: legacy }))
    expect(eml).toContain('X-HBCN-Review-Rule-Snapshot-Status: not_recorded')
    expect(eml).toContain('X-HBCN-Review-Rule-Snapshot-Hash: unknown')
    expect(draft([], { reviewVersion: { ...legacy, task_code: 'OTHER' } }).reviewVersion).toBeNull()
    expect(mailEml({ to: '', subject: '', body: '', reviewVersion: {
      ...legacy, task_code: 'TEST\r\nBcc: injected',
    } })).not.toContain('\r\nBcc:')
  })
  it('does not invent completion from empty, stale or recheck results', () => {
    const completed = { status: 'completed' } as TaskDetail
    for (const mail of [draft([], { detail: completed }),
      draft([syntheticFinding('pass')], { detail: completed, reviewVerified: false }),
      draft([syntheticFinding('pass')], { detail: { ...completed, needs_recheck: true } })]) {
      expect(mail.subject).not.toContain('Document review completed')
      expect(mail.body).not.toContain('task is recorded as completed')
      expect(mail.to).toBe('')
    }
    expect(draft([syntheticFinding('pass')], { detail: completed }).subject).toContain('Document review completed')
  })
  it('keeps legacy discrepancy facts and requests once without embedding evidence or long status labels', () => {
    const result = { status: 'fail', rule_name: '收款人核实', why: 'DEF 与 EFG 不同',
      suggestion: '请补充主体关系说明', detail: [['发票收款人', 'EFG']] } as CheckResult
    const finding = { ...syntheticFinding('fail'), rule_id: 'R01S01', rule_name: result.rule_name,
      reason: result.why, suggestion: result.suggestion, evidence: result.detail }
    const mail = draft([finding, finding], { results: [result, result], language: 'zh' })
    expect(count(mail.body, 'DEF 与 EFG 不同')).toBe(1)
    expect(mail.body).toContain('请补充主体关系说明')
    expect(mail.body).not.toContain('发票收款人: EFG')
    expect(mail.body).not.toMatch(/AI 风险: 未评定|待核实或处置|无待处置事项/)
    expect(mail.body).not.toContain('一个月')
  })
  it('keeps explicit high facts without guessing grades or reusing stale conclusions', () => {
    const finding = { ...syntheticFinding('fail'), reason: 'Actual business fact', risk_level: 'high' as const }
    expect(draft([finding]).body).toMatch(/high/i)
    const unrated = draft([{ ...finding, risk_level: null }]).body
    expect(unrated).toContain('Actual business fact')
    expect(unrated).not.toMatch(/AI risk:|Unrated/)
    const stale = draft([finding], { reviewVerified: false, results: [{ why: 'OLD_RAW_FAILURE' } as CheckResult] }).body
    expect(stale).not.toContain('Actual business fact')
    expect(stale).not.toContain('OLD_RAW_FAILURE')
  })
  it('round trips Unicode and literal HTML as plain text and blocks To and Subject header injection', () => {
    const subject = '审核邮件😀'.repeat(30) + '\r\nBcc: injected'
    const body = '<script>alert(1)</script>\n请补充发票\nDEF ≠ EFG'
    const [headers, content] = mailEml({ to: 'review@example.invalid\r\nBcc: evil', subject, body }).split('\r\n\r\n')
    expect(headers).not.toContain('\r\nBcc:')
    expect(headers).toContain('Content-Type: text/plain; charset=UTF-8')
    expect(headers).not.toContain('text/html')
    expect(headers).toContain('X-Unsent: 1')
    const words = [...headers.matchAll(/=\?UTF-8\?B\?([^?]+)\?=/g)]
    expect(words.map(m => decode(m[1])).join('')).toBe(subject.replace(/[\r\n]/g, ' '))
    expect(words.every(m => m[0].length <= 75)).toBe(true)
    expect(decode(content.replace(/\s/g, ''))).toBe(body)
  })
  it('retains disposed high facts but removes their requests and all disposed nonhigh issues', () => {
    const high = { ...syntheticFinding('fail'), rule_id: 'HIGH', reason: 'Important high fact', risk_level: 'high' as const,
      suggestion: 'RESOLVED_HIGH_REQUEST', resolution: { ...resolved, action: 'approve_exception' as const } }
    const low = { ...syntheticFinding('needs_review'), reason: 'RESOLVED_OTHER_FACT', suggestion: 'RESOLVED_OTHER_REQUEST', resolution: resolved }
    const body = draft([high, low]).body
    expect(body).toContain('Important high fact')
    expect(body).toMatch(/high/i)
    expect(body).not.toMatch(/RESOLVED_HIGH_REQUEST|RESOLVED_OTHER_FACT|RESOLVED_OTHER_REQUEST/)
    expect(body).not.toContain('Please provide the relevant explanations and supporting documents')
  })
  it('collapses technical-only issues to one internal review notice without old requests or false completion', () => {
    const failed = { ...syntheticFinding('pass'), requires_resolution: false, suggestion: 'TECH_OLD_REQUEST', risk_level: 'high' as const,
      c1_review: { status: 'needs_review' as const, service_error: 'glm_review_failed' } }
    const parsing = { ...syntheticFinding('needs_review'), rule_id: 'PARSING_READY', suggestion: 'PARSING_OLD_REQUEST' }
    const body = draft([failed, parsing, traced('pass', 'ORIGINAL_PASS'), traced('not_applicable', 'ORIGINAL_NA')], { language: 'zh' }).body
    expect(body).toContain('内部复核')
    expect(count(body, '内部复核')).toBe(1)
    expect(body).not.toMatch(/TECH_OLD_REQUEST|PARSING_OLD_REQUEST|OLD_CUSTOMER_REQUEST|ORIGINAL_PASS|ORIGINAL_NA/)
    expect(body).not.toMatch(/AI 风险:|AI 执行失败/)
    const mail = draft([failed], { detail: { status: 'completed' } as TaskDetail })
    expect(mail.subject).not.toContain('Document review completed')
  })
  it('does not expand ordinary low pass details or append unconditional customer requests', () => {
    const low = { ...syntheticFinding('pass'), reason: 'LOW_DETAIL', suggestion: 'LOW_REQUEST', risk_level: 'low' as const }
    const pending = { ...syntheticFinding('needs_review'), reason: 'Unverified invoice fact', suggestion: 'LEGACY_INVOICE_REQUEST' }
    const body = draft([low, pending]).body
    expect(body).not.toMatch(/LOW_DETAIL|LOW_REQUEST|AI risk summary|Pending clarification \/ handling/)
    expect(body).toContain('Unverified invoice fact')
    expect(body).toContain('LEGACY_INVOICE_REQUEST')
    expect(body).not.toContain('Please provide the relevant explanations and supporting documents')
  })
  it('describes proposed files honestly without pretending the EML contains real attachments', () => {
    const input = [syntheticFinding('needs_review')]
    expect(draft(input).body).not.toMatch(/Proposed attachments|已附|Attached files/)
    const mail = draft(input, { attachments: [{ id: 10, doc_code: 'PI-10' } as DocumentOut] })
    expect(mail.body).toContain('PI-10')
    expect(mail.body).toMatch(/Proposed attachments|add.*manually/i)
    expect(mail.body).not.toMatch(/have attached|files are attached|已附/)
    expect(mailEml(mail)).not.toMatch(/multipart\/mixed|Content-Disposition: attachment/)
  })
})

it('uses current C1 facts instead of the old R07S02 request', () => {
  const finding = { ...syntheticFinding('needs_review'), rule_id: 'R07S02', suggestion: 'OLD_R07S02_REQUEST',
    c1_review: { status: 'needs_review' as const, reason: 'Current C1 factual gap USD 900 on 2026-11-03' } }
  const body = draft([finding]).body
  expect(body).toContain('Current C1 factual gap USD 900 on 2026-11-03')
  expect(body).not.toContain('OLD_R07S02_REQUEST')
})
it.each(['fail', 'needs_review'])('preserves original %s facts despite an R17S01 technical evidence issue', status => {
  const reason = 'CNY 12,000.50 vs USD 9,000.25; 2026-10-12 vs 2026-11-03'
  const body = draft([traced(status, reason)], { language: 'zh' }).body
  expect(body).toContain(reason)
  expect(body).toContain('未核实')
  expect(body).not.toContain('OLD_CUSTOMER_REQUEST')
})
it('deduplicates only exact issues on the same known material, preserving separate documents and fact values', () => {
  const issue = { ...syntheticFinding('needs_review'), reason: 'CNY 100 on 2026-11-03', suggestion: 'Same request',
    related_fields: [{ doc_id: 10, field_key: 'amount' }] }
  const same = { ...issue, rule_id: 'OTHER_RULE' }
  expect(count(draft([issue, same]).body, issue.reason)).toBe(1)
  expect(count(draft([issue, { ...same, related_fields: [{ doc_id: 20, field_key: 'amount' }] }]).body, issue.reason)).toBe(2)
  const variants = ['USD 100 on 2026-11-03', 'CNY 101 on 2026-11-03', 'CNY 100 on 2026-11-04']
  const body = draft([issue, ...variants.map(reason => ({ ...same, reason }))]).body
  for (const value of [issue.reason, ...variants]) expect(body).toContain(value)
  const unknown = { ...issue, related_fields: [] }
  expect(count(draft([unknown, { ...unknown, rule_id: 'UNKNOWN_OTHER' }]).body, issue.reason)).toBe(2)
  expect(count(draft([unknown, unknown]).body, issue.reason)).toBe(1)
})
