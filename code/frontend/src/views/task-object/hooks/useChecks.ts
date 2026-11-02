import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '@/api'
import type { BusinessReviewFinding, CheckResult, FieldSource, Reviewer, TaskDetail } from '@/types'
import { documentUrl } from '@/utils'
import { useAuthStore } from '@/stores/auth'
import { createFeedbackMail, mailText, mailEml, summarizeClarifications, type MailLanguage, type MailKind, type ClarificationRound } from '../feedbackMail'

export type RowData = {
  key: number
  label: string
  value: string
  flag: string
  source: FieldSource | null
}

// 规则明细行：[label, value, flag, source?] → 结构化
export function toRows(detail: (string | FieldSource | null)[][]): RowData[] {
  return detail.map((row, i) => ({
    key: i,
    label: String(row[0] ?? ''),
    value: String(row[1] ?? ''),
    flag: String(row[2] ?? ''),
    source: (row[3] as FieldSource) || null,
  }))
}

/**
 * 规则核对 + 任务详情 + 回复邮件草稿。
 */
export function useChecks(
  code: string,
  displayName: string,
  message: MessageInstance,
  reviewPending = 0,
  reviewFindings: BusinessReviewFinding[] = [],
  reviewVerified = false,
  reviewVersion = '',
  reviewLoaded = false,
) {
  const [detail, setDetail] = useState<TaskDetail | null>(null)
  const [results, setResults] = useState<CheckResult[]>([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState(false)
  const loadVersion = useRef(0)
  const [running, setRunning] = useState(false)
  const [acting, setActing] = useState(false)
  const [comment, setComment] = useState('')

  // 回复邮件草稿（A 类客户澄清 / B 类最终结论，由 mailKind 切换）
  const [mailKind, setMailKind] = useState<MailKind>('clarification')
  const [mail, setMail] = useState({ to: '', subject: '', body: '' })
  const generatedDraft = useRef<{ code: string; kind: MailKind; subject: string; body: string } | null>(null)
  const [mailVersion, setMailVersion] = useState<string | null>(null)
  const currentMailVersion = `${code}:${mailKind}:${reviewVerified ? reviewVersion : 'unverified'}`
  const mailEdited = generatedDraft.current?.code === code && generatedDraft.current?.kind === mailKind
    ? mail.subject !== generatedDraft.current.subject || mail.body !== generatedDraft.current.body
    : !generatedDraft.current && Boolean(mail.subject || mail.body)
  const mailStale = Boolean(mail.subject || mail.body) && (mailVersion !== currentMailVersion || !reviewLoaded)
  const [includeAttachments, setIncludeAttachments] = useState(true)
  const [mailLanguage, setMailLanguage] = useState<MailLanguage>('en')

  // A 类·客户澄清历史（多轮，归经办人所有；审核人只读）。本轮前端用 localStorage 暂存。
  const clarificationKey = `feedback:clarifications:${code}`
  const [clarifications, setClarifications] = useState<ClarificationRound[]>([])
  useEffect(() => {
    try {
      const raw = localStorage.getItem(clarificationKey)
      setClarifications(raw ? (JSON.parse(raw) as ClarificationRound[]) : [])
    } catch { setClarifications([]) }
  }, [clarificationKey])
  const persistClarifications = useCallback((rounds: ClarificationRound[]) => {
    setClarifications(rounds)
    try { localStorage.setItem(clarificationKey, JSON.stringify(rounds)) } catch { /* ignore quota */ }
  }, [clarificationKey])

  // B 类·指定终审审核人（默认取列表第一个）。
  const [reviewers, setReviewers] = useState<Reviewer[]>([])
  const [assignedReviewerId, setAssignedReviewerId] = useState<number | null>(null)
  useEffect(() => {
    let alive = true
    void api.listReviewers().then((list) => {
      if (!alive) return
      setReviewers(list)
      setAssignedReviewerId((prev) => prev ?? (list[0]?.id ?? null))
    }).catch(() => { if (alive) setReviewers([]) })
    return () => { alive = false }
  }, [])


  const counts = useMemo(() => {
    const c: Record<string, number> = { pass: 0, fail: 0, warn: 0 }
    for (const r of results) c[r.status] = (c[r.status] || 0) + 1
    return c
  }, [results])

  const flagged = useMemo(() => results.filter((r) => r.status !== 'pass'), [results])

  const attachableDocs = useMemo(
    () => (detail?.documents ?? []).filter((d) => !!d.pdf_file),
    [detail],
  )

  const docUrl = useCallback(
    (pf: string) => documentUrl(pf),
    [],
  )

  // 下载 / 新标签页打开某单据原件
  const downloadDoc = useCallback(
    (d: { doc_code: string; pdf_file?: string | null }) => {
      if (!d.pdf_file) {
        message.info('该单据暂无原件 PDF')
        return
      }
      void (async () => {
        try {
          const response = await fetch(documentUrl(d.pdf_file!), {
            headers: { Authorization: `Bearer ${useAuthStore.getState().token}` },
          })
          if (!response.ok) throw new Error(String(response.status))
          const url = URL.createObjectURL(await response.blob())
          const a = document.createElement('a')
          a.href = url; a.download = `${d.doc_code}.pdf`; a.click()
          setTimeout(() => URL.revokeObjectURL(url), 1000)
          message.success('原件已下载，请核对后手动添加到邮件附件')
        } catch { message.error('原件下载失败，请确认访问权限及原件是否存在') }
      })()
    },
    [docUrl, message],
  )

  // Only explicit regeneration replaces an edited draft; recipients are never guessed.
  const assignedReviewer = useMemo(
    () => reviewers.find((r) => r.id === assignedReviewerId) ?? null,
    [reviewers, assignedReviewerId],
  )
  const genMail = useCallback(() => {
    const draft = createFeedbackMail({ code, detail, results, reviewPending,
      reviewFindings, reviewVerified, comment, displayName, kind: mailKind, language: mailLanguage,
      attachments: includeAttachments ? attachableDocs : [],
      clarificationHistory: mailKind === 'final' ? clarifications : [],
    })
    const sameDraft = generatedDraft.current?.code === code && generatedDraft.current?.kind === mailKind
    generatedDraft.current = { code, kind: mailKind, subject: draft.subject, body: draft.body }
    // B 类默认收件人 = 指定审核人；A 类不猜收件人。
    const defaultTo = mailKind === 'final' ? (assignedReviewer?.display_name ?? '') : ''
    setMail((previous) => ({ ...draft, to: sameDraft ? previous.to : defaultTo }))
    setMailVersion(currentMailVersion)
  }, [code, detail, results, reviewPending, reviewFindings, reviewVerified, comment,
    displayName, mailKind, mailLanguage, includeAttachments, attachableDocs,
    clarifications, assignedReviewer, currentMailVersion])

  useEffect(() => {
    if (!reviewLoaded || !detail || detail.task_code !== code) return
    if ((generatedDraft.current && (generatedDraft.current.code !== code || generatedDraft.current.kind !== mailKind))
      || (mailVersion !== currentMailVersion && !mailEdited)) genMail()
  }, [code, detail, reviewLoaded, mailKind, mailVersion, currentMailVersion, mailEdited, genMail])

  // A 类：把当前草稿归档为一轮客户澄清历史，并清空当前草稿以便起草下一轮。
  const archiveClarification = useCallback(() => {
    if (!mail.subject && !mail.body) { message.info('当前澄清草稿为空，无需归档'); return }
    const round: ClarificationRound = {
      seq: (clarifications.at(-1)?.seq ?? 0) + 1,
      createdAt: new Date().toISOString(), authorName: displayName,
      to: mail.to, subject: mail.subject, body: mail.body,
    }
    persistClarifications([...clarifications, round])
    generatedDraft.current = null
    setMail({ to: '', subject: '', body: '' })
    setMailVersion(null)
    message.success(`已归档第 ${round.seq} 轮客户澄清；可起草下一轮或切换到最终结论`)
  }, [mail, clarifications, displayName, persistClarifications, message])

  // B 类：把历次澄清摘要插入当前最终结论正文顶部。
  const insertClarificationSummary = useCallback(() => {
    const summary = summarizeClarifications(clarifications, mailLanguage === 'en')
    if (!summary) { message.info('暂无客户澄清历史可引用'); return }
    setMail((previous) => ({ ...previous, body: `${summary}${previous.body}` }))
  }, [clarifications, mailLanguage, message])

  const copyMail = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(mailText(mail))
      message.success('邮件草稿已复制；附件需手动添加')
    } catch { message.error('复制失败，请手动选择复制') }
  }, [mail, message])

  const downloadMail = useCallback(() => {
    const url = URL.createObjectURL(new Blob([mailEml(mail)], { type: 'message/rfc822' }))
    const a = document.createElement('a')
    a.href = url; a.download = `${mailKind === 'final' ? 'final' : 'clarification'}-${code}.eml`; a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    message.success('邮件草稿已下载，未发送；附件需手动添加')
  }, [mail, code, message])

  // 初始化：并行拉取详情 + 结果
  const load = useCallback(async () => {
    const version = ++loadVersion.current
    setLoading(true)
    setLoadError(false)
    try {
      const [d, r] = await Promise.all([api.taskDetail(code), api.getResults(code)])
      if (version !== loadVersion.current) return
      setDetail(d)
      setResults(r)
    } catch (error) {
      if (version !== loadVersion.current) return
      setLoadError(true)
      throw error
    } finally {
      if (version === loadVersion.current) setLoading(false)
    }
  }, [code])

  useEffect(() => () => { loadVersion.current += 1 }, [code])

  const refreshResults = useCallback(async () => {
    const r = await api.getResults(code)
    setResults(r)
  }, [code])

  // 字段被更正后：即时把已展示的规则明细值替换为新值（判定仍需「重新核对」才会重算）
  const patchFieldValue = useCallback(
    (docId: number, fieldKey: string, newValue: string) => {
      setResults((prev) =>
        prev.map((r) => {
          let touched = false
          const detail = (r.detail as (string | FieldSource | null)[][]).map((row) => {
            const src = row[3] as FieldSource | null
            if (src && src.doc_id === docId && src.field_key === fieldKey) {
              touched = true
              return [row[0], newValue, row[2], row[3]]
            }
            return row
          })
          return touched ? { ...r, detail } : r
        }),
      )
    },
    [],
  )

  const run = useCallback(async () => {
    setRunning(true)
    try {
      const res = await api.runChecks(code)
      setResults(res.results)
      await load()
      message.success(
        `核对完成：${res.counts.pass || 0} 通过 / ${res.counts.fail || 0} 不通过 / ${
          res.counts.warn || 0
        } 提示`,
      )
    } catch {
      /* 拦截器已提示 */
    } finally {
      setRunning(false)
    }
  }, [code, load, message])

  const doReturn = useCallback(async () => {
    setActing(true)
    try {
      const t = await api.returnTask(code, comment)
      setDetail((prev) => (prev ? { ...prev, status: t.status } : prev))
      message.warning('已退回待补件，请通过邮件草稿通知经办人')
    } catch {
      /* ignore */
    } finally {
      setActing(false)
    }
  }, [code, comment, message])

  const doComplete = useCallback(async () => {
    setActing(true)
    try {
      const t = await api.completeTask(code, comment)
      setDetail((prev) => (prev ? { ...prev, status: t.status } : prev))
      message.success('任务已审核通过并归档')
    } catch {
      /* ignore */
    } finally {
      setActing(false)
    }
  }, [code, comment, message])

  return {
    detail,
    setDetail,
    results,
    loading,
    loadError,
    running,
    acting,
    comment,
    setComment,
    mail,
    setMail,
    mailStale,
    mailKind,
    setMailKind,
    clarifications,
    archiveClarification,
    insertClarificationSummary,
    reviewers,
    assignedReviewerId,
    setAssignedReviewerId,
    includeAttachments,
    setIncludeAttachments,
    counts,
    flagged,
    attachableDocs,
    docUrl,
    downloadDoc,
    genMail,
    mailLanguage,
    setMailLanguage,
    downloadMail,
    copyMail,
    load,
    refreshResults,
    patchFieldValue,
    run,
    doReturn,
    doComplete,
  }
}
