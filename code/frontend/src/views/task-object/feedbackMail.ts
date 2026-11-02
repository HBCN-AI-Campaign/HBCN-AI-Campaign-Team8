import type { BusinessReviewFinding, CheckResult, DocumentOut, TaskDetail } from '@/types'
import { findingNeedsAction } from './reviewSnapshot'

export type MailLanguage = 'en' | 'zh'
/**
 * 回复类型（与语言正交）：
 * - clarification（A 类·客户澄清/补件）：经办人可多轮向客户发出，催补件 / 问询风险事件，不构成审批。
 * - final（B 类·最终结论）：经办人起草定稿，提交指定审核人终审放行。
 */
export type MailKind = 'clarification' | 'final'
export interface FeedbackMail { to: string; subject: string; body: string }

/** 一轮已归档的客户澄清记录（A 类历史，归经办人所有；审核人只读）。 */
export interface ClarificationRound {
  seq: number
  createdAt: string
  authorName: string
  to: string
  subject: string
  body: string
}

interface MailIssue { name: string; reason: string; request: string; evidence: string[] }

function collectIssues(reviewVerified: boolean, reviewFindings: BusinessReviewFinding[]): MailIssue[] {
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
  return issues.filter((r, i) => issues.findIndex((other) => other.name === r.name && other.reason === r.reason) === i)
}

export function createFeedbackMail(input: {
  code: string; detail: TaskDetail | null; results: CheckResult[]; reviewPending: number
  reviewFindings: BusinessReviewFinding[]; reviewVerified: boolean; comment: string
  displayName: string; kind: MailKind; language: MailLanguage; attachments: DocumentOut[]
  clarificationHistory?: ClarificationRound[]
}): FeedbackMail {
  const { code, detail, reviewFindings, reviewVerified, comment, displayName,
    kind, language, attachments, clarificationHistory = [] } = input
  const english = language === 'en'
  const unique = collectIssues(reviewVerified, reviewFindings)
  const unavailable = !reviewVerified || !reviewFindings.length
  const borrower = detail?.borrower || (english ? 'Borrower to be confirmed' : '借款人待核实')

  const lines = unique.map((r, i) => `${i + 1}. ${r.name}\n${r.reason}`
    + (r.evidence.length ? `\n${english ? 'Recorded evidence' : '已记录证据'}: ${r.evidence.join('; ')}` : '')
    + (r.request ? `\n${english ? 'Clarification / supporting documents requested' : '需澄清或补充材料'}: ${r.request}` : ''))
  const attachmentText = attachments.length ? `\n\n${english ? 'Proposed attachments (add the files manually before sending)' : '拟附材料（发送前请手动添加原件）'}:\n`
    + attachments.map((doc, i) => `${i + 1}. ${doc.doc_code}`).join('\n') : ''

  if (kind === 'final') return buildFinalMail({ code, english, borrower, lines, unavailable,
    comment, displayName, attachmentText, clarificationHistory })
  return buildClarificationMail({ code, english, borrower, lines, unavailable,
    comment, displayName, attachmentText })
}

/** A 类·客户澄清/补件邮件（Sample 1 / 2 口吻：follow up + points need clarification + please supplement）。 */
function buildClarificationMail(input: {
  code: string; english: boolean; borrower: string; lines: string[]; unavailable: boolean
  comment: string; displayName: string; attachmentText: string
}): FeedbackMail {
  const { code, english, borrower, lines, unavailable, comment, displayName, attachmentText } = input
  const versionNotice = unavailable ? (english
    ? 'The current review version is unavailable or no longer valid. Refresh the review before finalising this clarification.\n\n'
    : '当前审核版本尚未取得或已失效，请刷新审核状态后再确认本澄清内容。\n\n') : ''
  const subject = english
    ? `Drawdown documents – clarification requested | ${borrower} | ${code}`
    : `提款单据澄清函｜${borrower}｜${code}`
  const body = english
    ? `Dear Sir/Madam,\n\nRegarding ${borrower}'s drawdown documents (reference ${code}), after reviewing the submitted materials, the following points require your clarification and/or supplementary documents:\n\n`
      + versionNotice + (lines.length ? lines.join('\n\n')
        : 'Please confirm the outstanding evidence listed in the current review report.\n')
      + (comment ? `\n\nAdditional notes:\n${comment}` : '') + attachmentText
      + `\n\nPlease provide the relevant explanations and supporting documents at your earliest convenience. This message is a clarification request and does not constitute approval.\n\nBest regards,\n${displayName}`
    : `您好，\n\n关于 ${borrower} 的提款单据（任务 ${code}），经初步审核，以下事项需贵司进一步澄清并/或补充材料：\n\n`
      + versionNotice + (lines.length ? lines.join('\n\n')
        : '请确认当前审核报告中列示的待处理证据。\n')
      + (comment ? `\n\n补充说明：\n${comment}` : '') + attachmentText
      + `\n\n请尽快提供对应的情况说明和支持材料。本函为澄清/补件问询，不构成审批结论。\n\n谢谢。\n${displayName}`
  return { to: '', subject, body }
}

/** B 类·最终结论邮件（提交指定审核人终审；可汇总引用历次澄清结论）。 */
function buildFinalMail(input: {
  code: string; english: boolean; borrower: string; lines: string[]; unavailable: boolean
  comment: string; displayName: string; attachmentText: string; clarificationHistory: ClarificationRound[]
}): FeedbackMail {
  const { code, english, borrower, lines, unavailable, comment, displayName,
    attachmentText, clarificationHistory } = input
  const versionNotice = unavailable ? (english
    ? 'The current review version is unavailable or no longer valid. Refresh the review before submitting this conclusion for final approval.\n\n'
    : '当前审核版本尚未取得或已失效，请刷新审核状态后再提交终审。\n\n') : ''
  const historySummary = summarizeClarifications(clarificationHistory, english)
  const subject = english
    ? `Final review conclusion for approval | ${borrower} | ${code}`
    : `最终审核结论（待终审）｜${borrower}｜${code}`
  const body = english
    ? `Dear reviewer,\n\nFor ${borrower}'s drawdown documents (reference ${code}), the operator review is complete. This draft conclusion is submitted for your final approval.\n\n`
      + versionNotice
      + (lines.length ? `Outstanding / noted items:\n${lines.join('\n\n')}\n\n`
        : 'No unresolved items remain in the current review.\n\n')
      + historySummary
      + (comment ? `Operator's note:\n${comment}\n` : '') + attachmentText
      + `\n\nPlease review and advise whether this conclusion can be finalised. Any deadline or undertaking should be confirmed before release.\n\nBest regards,\n${displayName}`
    : `您好，\n\n关于 ${borrower} 的提款单据（任务 ${code}），经办初审已完成，现将草拟的最终结论提交您终审。\n\n`
      + versionNotice
      + (lines.length ? `待决 / 关注事项：\n${lines.join('\n\n')}\n\n`
        : '当前审核记录中已无未决事项。\n\n')
      + historySummary
      + (comment ? `经办说明：\n${comment}\n` : '') + attachmentText
      + `\n\n请终审确认本结论是否可定稿。相关期限及承诺请在放行前确认。\n\n谢谢。\n${displayName}`
  return { to: '', subject, body }
}

/** 把多轮客户澄清结论拼成 B 类正文可插入的摘要段。 */
export function summarizeClarifications(history: ClarificationRound[], english: boolean): string {
  if (!history.length) return ''
  const header = english ? `Client clarification history (${history.length} round(s)):\n` : `客户澄清历史（共 ${history.length} 轮）：\n`
  const items = history.map((round) => {
    const when = round.createdAt?.slice(0, 10) || ''
    return english
      ? `- Round ${round.seq}${when ? ` (${when})` : ''}: ${round.subject}`
      : `- 第 ${round.seq} 轮${when ? `（${when}）` : ''}：${round.subject}`
  })
  return `${header}${items.join('\n')}\n\n`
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
