import { describe, expect, it } from 'vitest'
import { createFeedbackMail, mailEml } from '../src/views/task-object/feedbackMail'
import type { CheckResult, TaskDetail } from '../src/types'
import { syntheticFinding } from './fixtures/synthetic-review'

const base = { code: 'UI-TEST', detail: null, results: [], reviewPending: 0,
  reviewFindings: [], reviewVerified: false, comment: '', displayName: '审核人',
  language: 'en' as const, attachments: [] }

describe('feedback mail evidence and draft boundaries', () => {
  it('does not invent approval from empty results or a completed status', () => {
    const mail = createFeedbackMail({ ...base, detail: { status: 'completed' } as TaskDetail, reviewVerified: true })
    expect(mail.body).toContain('does not constitute approval')
    expect(mail.to).toBe('')
    expect(mail.body).not.toContain('Dominik')
  })
  it('includes actual discrepancies, evidence and requested documents once', () => {
    const result = { status: 'fail', rule_name: '收款人核实', why: 'DEF 与 EFG 不同',
      suggestion: '请补充主体关系说明', detail: [['发票收款人', 'EFG']] } as CheckResult
    const finding = { ...syntheticFinding('fail'), rule_name: result.rule_name, why: result.why, reason: result.why,
      suggestion: result.suggestion, evidence: result.detail }
    const mail = createFeedbackMail({ ...base, results: [result, result], reviewFindings: [finding, finding], reviewVerified: true, language: 'zh' })
    expect(mail.body.match(/1\. 收款人核实/g)).toHaveLength(1)
    expect(mail.body).toContain('发票收款人: EFG')
    expect(mail.body).toContain('请补充主体关系说明')
    expect(mail.body).not.toContain('一个月')
  })
  it('does not reuse original rule failures when the current review is unavailable', () => {
    const result = { status: 'fail', rule_name: '旧规则', why: '旧字段缺失', suggestion: '旧建议', detail: [] } as unknown as CheckResult
    const mail = createFeedbackMail({ ...base, results: [result], language: 'zh' })
    expect(mail.body).toContain('当前审核版本尚未取得或已失效')
    expect(mail.body).not.toContain('旧字段缺失')
  })
  it('round trips long Unicode headers/body and prevents injected headers', () => {
    const subject = '审核邮件😀'.repeat(30)
    const body = '请补充发票\nEvidence: DEF ≠ EFG'
    const eml = mailEml({ to: 'review@example.invalid\r\nBcc: evil', subject, body })
    const [headers, content] = eml.split('\r\n\r\n')
    expect(headers).not.toContain('\r\nBcc:')
    expect(headers).toContain('X-Unsent: 1')
    const encoded = [...headers.matchAll(/=\?UTF-8\?B\?([^?]+)\?=/g)]
    const decode = (s: string) => new TextDecoder().decode(Uint8Array.from(atob(s), c => c.charCodeAt(0)))
    expect(encoded.map(m => decode(m[1])).join('')).toBe(subject)
    expect(decode(content.replace(/\s/g, ''))).toBe(body)
    expect(encoded.every(m => m[0].length <= 75)).toBe(true)
  })
})
