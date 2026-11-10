import type { BusinessReviewFinding, BusinessReviewVersion, CheckResult, DocumentOut, TaskDetail } from '@/types'
import { findingNeedsAction } from './reviewSnapshot'
import { findingRisk, aiExecutionError } from './reviewRisk'

export type MailLanguage = 'en' | 'zh'
export interface FeedbackMail {
  to: string; subject: string; body: string
  /** Server identity captured when this draft was generated, never at export. */
  reviewVersion?: BusinessReviewVersion | null
}

function traceIssues(finding: BusinessReviewFinding): Record<string, unknown>[] {
  const review = finding.c1_review as Record<string, unknown> | null | undefined
  const trace = review?.trace ?? finding.model_trace
  return Array.isArray(trace) ? trace.filter((item): item is Record<string, unknown> =>
    Boolean(item && typeof item === 'object' && typeof (item as Record<string, unknown>).analysis_issue === 'string')) : []
}

function sourceKey(finding: BusinessReviewFinding): string {
  const fields = finding.related_fields ?? []
  const ids = new Set<number>()
  const visit = (value: unknown): void => {
    if (!value || typeof value !== 'object') return
    if (Array.isArray(value)) { value.forEach(visit); return }
    const row = value as Record<string, unknown>
    if (typeof row.doc_id === 'number') ids.add(row.doc_id)
    Object.values(row).forEach(visit)
  }
  visit(finding.evidence_refs)
  visit(finding.evidence)
  const review = finding.c1_review as Record<string, unknown> | null | undefined
  visit(review?.evidence_refs)
  visit(review?.evidence)
  const docs = [...ids].sort((a, b) => a - b).join(',')
  if (fields.length) return `fields:${JSON.stringify([...fields]
    .map(field => [field.doc_id, field.field_key] as [number, string])
    .sort((a, b) => a[0] - b[0] || a[1].localeCompare(b[1])))}:docs:${docs}`
  return docs ? `docs:${docs}` : `rule:${finding.rule_id}:finding:${finding.finding_id}`
}

function onlyInternalAnalysis(finding: BusinessReviewFinding): boolean {
  if (finding.business_conflict) return false
  const issues = traceIssues(finding)
  return issues.length > 0 && issues.every(item => {
    const original = item.original_result as Record<string, unknown> | undefined
    return original && (original.status === 'pass' || original.status === 'not_applicable')
  })
}

function issueReason(finding: BusinessReviewFinding): string {
  const originals = traceIssues(finding).map(item => item.original_result as Record<string, unknown> | undefined)
    .filter((item): item is Record<string, unknown> => Boolean(item
      && (item.status === 'fail' || item.status === 'needs_review')))
  const reasons = originals.map(item => typeof item.reason === 'string' ? item.reason : '').filter(Boolean)
  return [...new Set(reasons)].join('\n') || finding.c1_review?.reason
    || finding.c1_review?.why || finding.reason || finding.why
}

function hasUnverifiedOriginal(finding: BusinessReviewFinding): boolean {
  return traceIssues(finding).some(item => {
    const original = item.original_result as Record<string, unknown> | undefined
    return original && (original.status === 'fail' || original.status === 'needs_review')
  })
}

export function createFeedbackMail(input: {
  code: string; detail: TaskDetail | null; results: CheckResult[]; reviewPending: number
  reviewFindings: BusinessReviewFinding[]; reviewVerified: boolean; comment: string
  displayName: string; language: MailLanguage; attachments: DocumentOut[]
  reviewVersion?: BusinessReviewVersion | null
}): FeedbackMail {
  const { code, detail, reviewFindings, reviewPending, reviewVerified,
    comment, displayName, language, attachments } = input
  const unresolvedExecution = reviewFindings.some(finding =>
    (Boolean(aiExecutionError(finding)) || traceIssues(finding).length > 0)
    && (!finding.resolution || findingNeedsAction(finding)))
  const completed = detail?.status === 'completed' && !detail.needs_recheck && reviewVerified
    && reviewPending === 0 && reviewFindings.length > 0 && !unresolvedExecution
    && !reviewFindings.some(findingNeedsAction)
  const internalReviewNeeded = reviewVerified && reviewFindings.some(finding =>
    (!finding.resolution || findingNeedsAction(finding))
    && (Boolean(aiExecutionError(finding)) || onlyInternalAnalysis(finding) || finding.rule_id === 'PARSING_READY'))
  const items = reviewVerified ? reviewFindings.flatMap(finding => {
    if (finding.rule_id === 'PARSING_READY' || aiExecutionError(finding) || onlyInternalAnalysis(finding)) return []
    const risk = findingRisk(finding)
    const pending = findingNeedsAction(finding) || (!finding.resolution && traceIssues(finding).length > 0)
    if (!pending && risk !== 'high') return []
    const reason = [...new Set([issueReason(finding), pending ? finding.completion_blocked_reason : '']
      .map(value => value?.trim()).filter(Boolean))].join('\n')
    return [{ finding, risk, pending, reason,
      request: !finding.resolution && !finding.c1_review ? finding.suggestion : '' }]
  }) : []
  const grouped = new Map<string, typeof items[number] & { ruleIds: string[] }>()
  for (const item of items) {
    const key = JSON.stringify([sourceKey(item.finding), item.reason, item.request, item.risk,
      item.pending, item.finding.resolution?.action ?? ''])
    const previous = grouped.get(key)
    if (previous) {
      if (!previous.ruleIds.includes(item.finding.rule_id)) previous.ruleIds.push(item.finding.rule_id)
    } else {
      grouped.set(key, { ...item, ruleIds: [item.finding.rule_id] })
    }
  }
  const unique = [...grouped.values()]
  const english = language === 'en'
  const unavailable = !reviewVerified || !reviewFindings.length
  const versionNotice = unavailable ? (english
    ? 'The current review version is unavailable or no longer valid. Refresh the review before finalising this draft.\n\n'
    : '当前审核版本尚未取得或已失效，请刷新审核状态后再确认草稿。\n\n') : ''
  const borrower = detail?.borrower || (english ? 'Borrower to be confirmed' : '借款人待核实')
  const lines = unique.map((item, i) => `${i + 1}. ${item.ruleIds.join(', ')} ${item.finding.rule_name}`
    + (item.reason ? `\n${item.reason}` : '')
    + (item.risk === 'high' ? `\n${english ? 'High risk' : '高风险'}` : '')
    + (item.finding.resolution ? ` · ${english ? 'Disposition recorded' : '已登记处置'}` : '')
    + (item.pending ? ` · ${hasUnverifiedOriginal(item.finding)
      ? english ? 'Unverified' : '未核实' : english ? 'Pending confirmation' : '待确认'}` : '')
    + (item.request ? `\n${english ? 'Suggested follow-up (reviewer to confirm)' : '建议后续核实（发送前请审核人员确认）'}: ${item.request}` : ''))
  const internalText = internalReviewNeeded ? (english
    ? 'Internal review: recognition, evidence or execution items remain to be checked. This does not mean the customer materials are inconsistent; see the review record on the website.'
    : '仍有识别、证据或执行事项待内部复核；这不代表客户材料不符，详见网站审核记录。') : ''
  const attachmentText = attachments.length ? `\n\n${english ? 'Proposed attachments (add the files manually before sending)' : '拟附材料（发送前请手动添加原件）'}:\n`
    + attachments.map((doc, i) => `${i + 1}. ${doc.doc_code}`).join('\n') : ''
  const subject = english ? `${completed ? 'Document review completed' : 'Drawdown documents – clarification requested'} | ${borrower} | ${code}`
    : `${completed ? '单据审核完成' : '单据审核待澄清'}｜${borrower}｜${code}`
  const body = english
    ? `Dear colleague,\n\nRegarding ${borrower}'s drawdown documents (reference ${code}), ${completed ? 'the task is recorded as completed in the review system.' : 'the following matters require review and clarification. This draft does not constitute approval.'}\n\n`
      + versionNotice + [internalText, ...lines].filter(Boolean).join('\n\n')
      + (!lines.length && !internalText ? completed ? 'No unresolved items are recorded in the current review.\n' : 'Please confirm the outstanding matters against the review record before sending.\n' : '')
      + (comment ? `\n\nReviewer's note:\n${comment}` : '') + attachmentText
      + `\n\nBest regards,\n${displayName}`
    : `您好，\n\n关于 ${borrower} 的提款材料（任务 ${code}），${completed ? '系统记录的审核状态为已完成。' : '以下事项需进一步核实和补充说明；本草稿不构成审批结论。'}\n\n`
      + versionNotice + [internalText, ...lines].filter(Boolean).join('\n\n')
      + (!lines.length && !internalText ? completed ? '当前审核记录中无未决事项。\n' : '发送前请结合审核记录确认待处理事项。\n' : '')
      + (comment ? `\n\n审核说明：\n${comment}` : '') + attachmentText
      + `\n\n谢谢。\n${displayName}`
  const binding = input.reviewVersion
  return { to: '', subject, body, reviewVersion: binding?.schema === 'business-review-version/1'
    && binding.task_code === code ? { ...binding } : null }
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
  const binding = mail.reviewVersion
  // Encode each value as ASCII; metadata cannot inject an additional header.
  const headerValue = (value: string | number | null | undefined) =>
    value == null ? 'unknown' : encodeURIComponent(String(value))
  const versionHeaders = [
    ['Schema', binding?.schema], ['Status', binding?.status], ['Task', binding?.task_code],
    ['Run', binding?.run_id], ['Input-Hash', binding?.input_hash],
    ['Rule-Snapshot-Status', binding?.rule_snapshot_status],
    ['Rule-Snapshot-Hash', binding?.rule_snapshot_hash], ['Binding-Hash', binding?.binding_hash],
  ].map(([name, value]) => `X-HBCN-Review-${name}: ${headerValue(value)}`).join('\r\n')
  return `To: ${safeTo}\r\nSubject: ${subjectWords.join("\r\n ")}\r\nX-Unsent: 1\r\n${versionHeaders}\r\nMIME-Version: 1.0\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n${base64(mail.body).match(/.{1,76}/g)?.join('\r\n') ?? ''}\r\n`
}
