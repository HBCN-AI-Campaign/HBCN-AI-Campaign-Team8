import type { BusinessReviewFinding, CheckResult, DocumentOut, TaskDetail } from '@/types'
import { findingNeedsAction } from './reviewSnapshot'

export type MailLanguage = 'en' | 'zh'
export interface FeedbackMail { to: string; subject: string; body: string }

export function createFeedbackMail(input: {
  code: string; detail: TaskDetail | null; results: CheckResult[]; reviewPending: number
  reviewFindings: BusinessReviewFinding[]; reviewVerified: boolean; comment: string
  displayName: string; language: MailLanguage; attachments: DocumentOut[]
}): FeedbackMail {
  const { code, detail, reviewFindings, reviewPending, reviewVerified,
    comment, displayName, language, attachments } = input
  const completed = detail?.status === 'completed' && !detail.needs_recheck && reviewVerified
    && reviewPending === 0 && reviewFindings.length > 0 && !reviewFindings.some(findingNeedsAction)
  // Original CheckResult rows remain evidence in their own panel, not current conclusions.
  const issues = reviewVerified ? reviewFindings.filter(findingNeedsAction).map((r) => ({
    name: r.rule_name, reason: [r.reason ?? r.why,
      'completion_blocked_reason' in r && typeof r.completion_blocked_reason === 'string' ? r.completion_blocked_reason : '',
    ].filter(Boolean).join('\n'), request: r.suggestion,
    evidence: (r.evidence_refs ?? r.evidence ?? []).map(row => {
      if (Array.isArray(row)) return row.slice(0, 3).filter(cell => typeof cell === 'string' || typeof cell === 'number').join(': ')
      if (row && typeof row === 'object') return Object.entries(row)
        .filter(([key, cell]) => ['text', 'quote', 'doc_code', 'page', 'field', 'value'].includes(key)
          && (typeof cell === 'string' || typeof cell === 'number'))
        .map(([key, cell]) => `${key}: ${cell}`).join('; ')
      return typeof row === 'string' ? row : ''
    }).filter(Boolean),
  })) : []
  const unique = issues.filter((r, i) => issues.findIndex((other) => other.name === r.name && other.reason === r.reason) === i)
  const english = language === 'en'
  const unavailable = !reviewVerified || !reviewFindings.length
  const versionNotice = unavailable ? (english
    ? 'The current review version is unavailable or no longer valid. Refresh the review before finalising this draft.\n\n'
    : '当前审核版本尚未取得或已失效，请刷新审核状态后再确认草稿。\n\n') : ''
  const borrower = detail?.borrower || (english ? 'Borrower to be confirmed' : '借款人待核实')
  const lines = unique.map((r, i) => `${i + 1}. ${r.name}\n${r.reason}`
    + (r.evidence.length ? `\n${english ? 'Recorded evidence' : '已记录证据'}: ${r.evidence.join('; ')}` : '')
    + (r.request ? `\n${english ? 'Clarification / supporting documents requested' : '需澄清或补充材料'}: ${r.request}` : ''))
  const attachmentText = attachments.length ? `\n\n${english ? 'Proposed attachments (add the files manually before sending)' : '拟附材料（发送前请手动添加原件）'}:\n`
    + attachments.map((doc, i) => `${i + 1}. ${doc.doc_code}`).join('\n') : ''
  const subject = english ? `${completed ? 'Document review completed' : 'Drawdown documents – clarification requested'} | ${borrower} | ${code}`
    : `${completed ? '单据审核完成' : '单据审核待澄清'}｜${borrower}｜${code}`
  const body = english
    ? `Dear colleague,\n\nRegarding ${borrower}'s drawdown documents (reference ${code}), ${completed ? 'the task is recorded as completed in the review system.' : 'the following matters require review and clarification. This draft does not constitute approval.'}\n\n`
      + versionNotice + (lines.length ? lines.join('\n\n') : completed ? 'No unresolved items are recorded in the current review.\n' : 'Please refer to the current review report and confirm the outstanding evidence before finalising this email.\n')
      + (comment ? `\n\nReviewer's note:\n${comment}` : '') + attachmentText
      + (completed ? "" : `\n\nPlease provide the relevant explanations and supporting documents. Any required deadline or undertaking should be confirmed by the reviewer before sending.`) + `\n\nBest regards,\n${displayName}`
    : `您好，\n\n关于 ${borrower} 的提款材料（任务 ${code}），${completed ? '系统记录的审核状态为已完成。' : '以下事项需进一步核实和补充说明；本草稿不构成审批结论。'}\n\n`
      + versionNotice + (lines.length ? lines.join('\n\n') : completed ? '当前审核记录中无未决事项。\n' : '请先结合审核报告核实待处理证据，再确认本邮件内容。\n')
      + (comment ? `\n\n审核说明：\n${comment}` : '') + attachmentText
      + (completed ? "" : `\n\n请提供对应的情况说明和支持材料。适用的补充期限及承诺请由审核人员在发送前确认。`) + `\n\n谢谢。\n${displayName}`
  return { to: '', subject, body }
}

export const mailText = (mail: FeedbackMail) => `To: ${mail.to}\nSubject: ${mail.subject}\n\n${mail.body}`
export function mailEml(mail: FeedbackMail): string {
  const base64 = (text: string) => btoa(Array.from(new TextEncoder().encode(text), (byte) => String.fromCharCode(byte)).join(''))
  const safeTo = mail.to.replace(/[\r\n]/g, ' ')
  const subjectWords: string[] = []
  let chunk = ''
  for (const char of mail.subject.replace(/[\r\n]/g, ' ')) {
    if (new TextEncoder().encode(chunk + char).length > 42) { subjectWords.push(`=?UTF-8?B?${base64(chunk)}?=`); chunk = '' }
    chunk += char
  }
  if (chunk) subjectWords.push(`=?UTF-8?B?${base64(chunk)}?=`)
  return `To: ${safeTo}\r\nSubject: ${subjectWords.join("\r\n ")}\r\nX-Unsent: 1\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n${base64(mail.body).match(/.{1,76}/g)?.join('\r\n') ?? ''}\r\n`
}
