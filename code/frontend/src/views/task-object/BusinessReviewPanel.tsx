import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import {
  App,
  Alert,
  Button,
  Card,
  Collapse,
  Empty,
  Input,
  Space,
  Spin,
  Table,
  Tag,
  Typography,
} from 'antd'
import { CheckOutlined, ReloadOutlined } from '@ant-design/icons'
import { api } from '@/api'
import type { BusinessReviewFinding, BusinessReviewRun, FieldSource } from '@/types'
import { reviewEvidenceRows, validReviewLocation, type EvidenceDocument } from './reviewEvidence'
import { aiExecutionError, findingNotApplicable, findingRisk, isParsingDiagnostic } from './reviewRisk'
import GlossaryText from './glossary/GlossaryText'
import type { GlossaryIndex } from './glossary/glossaryData'
import RuleDataSources from './RuleDataSources'

const riskLabel: Record<NonNullable<BusinessReviewFinding['risk_level']>, string> = {
  high: '高风险', medium: '中风险', low: '低风险',
}

interface Props {
  code: string
  findingIds?: string[]
  compact?: boolean
  hideExecution?: boolean
  statusHandledByParent?: boolean
  inline?: boolean
  hasComparisonTable?: boolean
  comparisonTable?: ReactNode
  existingSources?: FieldSource[]
  focusRequest?: number
  focusFindingId?: string | null
  review: BusinessReviewRun | null
  loading: boolean
  onRefresh: (silent?: boolean, afterChange?: boolean) => Promise<BusinessReviewRun | null>
  canReview: boolean
  glossary?: GlossaryIndex
  documents?: EvidenceDocument[]
  onLocate?: (source?: FieldSource | null) => void
  onReviewChanged: (review: BusinessReviewRun) => void
  onProcessingFinished?: () => Promise<void>
  retrySlotId?: string
  supplementalNotes?: Record<string, string>
  onSupplementalNoteChange?: (findingId: string, value: string) => void
}

export default function BusinessReviewPanel({ code, findingIds, compact = false, hideExecution = false, statusHandledByParent = false, inline = false, hasComparisonTable = false, comparisonTable, focusFindingId, focusRequest, review, loading, onRefresh, canReview, glossary, documents = [], onLocate, onReviewChanged, onProcessingFinished, retrySlotId, supplementalNotes: controlledNotes, onSupplementalNoteChange }: Props) {
  const { message } = App.useApp()
  const [acting, setActing] = useState(false)
  const [resolving, setResolving] = useState<BusinessReviewFinding | null>(null)
  const [resolutionRunId, setResolutionRunId] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const [localSupplementalNotes, setLocalSupplementalNotes] = useState<Record<string, string>>({})
  const supplementalNotes = controlledNotes ?? localSupplementalNotes
  const [activeKeys, setActiveKeys] = useState<string[]>([])
  const explain = (text: string) => glossary ? <GlossaryText text={text} index={glossary} /> : text
  const defaultExpandedKeys = JSON.stringify(review?.is_current ? review.findings.filter(finding =>
    ['high', 'medium'].includes(findingRisk(finding) ?? '')).map(finding => finding.finding_id) : [])
  useEffect(() => { setActiveKeys(JSON.parse(defaultExpandedKeys) as string[]) }, [code, review?.run_id, defaultExpandedKeys])
  useEffect(() => {
    if (focusFindingId && review?.findings.some(finding => finding.finding_id === focusFindingId)) {
      setActiveKeys(keys => keys.includes(focusFindingId) ? keys : [...keys, focusFindingId])
    }
  }, [focusFindingId, focusRequest, code, review?.run_id])
  const generation = useRef(0)
  useEffect(() => {
    setResolving(null); setResolutionRunId(null); setReason(''); setLocalSupplementalNotes({}); setActing(false)
    return () => { generation.current += 1 }
  }, [code])
  const [retrySlotEl, setRetrySlotEl] = useState<HTMLElement | null>(null)
  useEffect(() => {
    if (!retrySlotId) { setRetrySlotEl(null); return }
    // The slot lives in a sibling component; poll briefly until it mounts.
    let tries = 0
    const find = () => {
      const node = document.getElementById(retrySlotId)
      if (node) { setRetrySlotEl(node); return }
      if (tries++ < 20) window.setTimeout(find, 50)
    }
    find()
  }, [retrySlotId, code, review?.run_id])

  const runReview = async (findingId?: string, reviewMode?: 'affected' | 'all') => {
    if (acting) return
    const current = generation.current
    const startedRunId = review?.run_id ?? null
    setActing(true)
    message.info('已提交审核请求，请等待返回；勿重复提交')
    try {
      const next = findingId
        ? supplementalNotes[findingId]?.trim()
          ? await api.runBusinessReview(code, undefined, [findingId], { supplemental_info: supplementalNotes[findingId].trim() })
          : await api.runBusinessReview(code, undefined, [findingId])
        : reviewMode ? await api.runBusinessReview(code, undefined, undefined, { review_mode: reviewMode })
          : await api.runBusinessReview(code)
      if (current !== generation.current) return
      onReviewChanged(next)
      message.success(['queued', 'running'].includes(next.execution?.status ?? '')
        ? '审核请求已接收，请查看服务端执行状态' : '已读取服务端审核状态')
    } catch {
      if (current !== generation.current) return
      // The POST may time out after the backend has already persisted a run.
      // Read the current snapshot only; never retry the mutating POST here.
      let recovered: BusinessReviewRun | null = null
      let newRun: BusinessReviewRun | null = null
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          const snapshot = await onRefresh(true, attempt === 0)
          if (current !== generation.current) return
          if (snapshot) {
            recovered = snapshot
            const isNewRun = snapshot.run_id != null && snapshot.run_id !== startedRunId
            if (isNewRun && snapshot.decision_model.status !== 'pending') {
              newRun = snapshot
              break
            }
          }
        } catch {
          // Keep the last known snapshot and try the bounded read once more.
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000))
        if (current !== generation.current) return
      }
      if (newRun) {
        onReviewChanged(newRun)
        message.warning('审核请求未正常返回，已读取本次新的审核结果；未重复提交审核')
      } else if (recovered) {
        onReviewChanged(recovered)
        message.warning('已读取服务端审核状态，请以当前版本和执行结果确认是否完成；未重复提交审核')
      } else {
        message.warning('审核请求未返回，当前结果未改变；请稍后刷新查看')
      }
    } finally {
      if (current === generation.current) {
        await onProcessingFinished?.().catch(() => {}) // Read snapshots only; never repeat the POST.
        setActing(false)
      }
    }
  }

  const resolutionFinding = review?.findings.find(finding => finding.finding_id === resolving?.finding_id)
  const canSaveResolution = Boolean(resolving && resolutionRunId != null && review?.run_id === resolutionRunId
    && review.is_current && canReview && resolutionFinding?.requires_resolution
    && !resolutionFinding.resolution_blocked_reason && resolutionFinding.status === resolving.status)

  const submit = async () => {
    if (!resolving || !canSaveResolution || acting || executing || preparing) return
    const current = generation.current
    const startedRunId = review?.run_id
    setActing(true)
    try {
      const action = resolving.status === 'fail' ? 'approve_exception' : 'acknowledge'
      const next = await api.resolveBusinessReview(code, resolving.finding_id, action, reason.trim())
      if (current !== generation.current) return
      onReviewChanged(next)
      message.success('审核处置和理由已记录')
      setResolving(null)
    } catch {
      if (current !== generation.current) return
      let recovered: BusinessReviewRun | null = null
      try {
        // Read independently: a failed parent refresh can unmount this reason draft.
        recovered = await api.businessReview(code, { silent: true })
      } catch {
        // The write may have committed; keep the draft without repeating it.
      }
      if (current !== generation.current) return
      if (!resolving.resolution && recovered?.is_current && recovered.run_id === startedRunId
        && recovered.findings.some(finding => finding.finding_id === resolving.finding_id && finding.resolution)) {
        onReviewChanged(recovered)
        setResolving(null)
        message.warning('保存响应未确认，已读取服务端处置记录；请核对记录，未重复提交。')
      } else {
        message.warning(resolving.resolution
          ? '处置修改结果未确认，新理由草稿已保留；请先核对服务端记录，勿重复提交。'
          : '处置保存结果未确认，理由草稿已保留；请先刷新核对，勿重复提交。')
      }
    } finally {
      if (current === generation.current) setActing(false)
    }
  }

  if (loading) return statusHandledByParent ? null : <Spin />
  if (!review) return statusHandledByParent ? null : <Alert type="error" showIcon banner className="review-compact-alert" message="业务审核结果暂不可用"
    action={<Button size="small" onClick={() => void onRefresh()}>刷新审核状态</Button>} />

  const current = review.is_current
  const executionFailures = review.findings.filter(finding => aiExecutionError(finding)).length
  const modelStatus = review.decision_model.status
  const executing = review.execution?.recovery_pending === true || ['queued', 'running'].includes(review.execution?.status ?? '')
  const preparing = ['parse', 'submit'].includes(review.execution?.stage ?? '')
  const retryable = review.execution?.retryable
    || (current && (review.retryable ?? (['partial', 'failed', 'error', 'interrupted', 'unknown'].includes(modelStatus) || executionFailures > 0)))
    || false
  const items = review.findings.filter(finding => !findingIds || findingIds.includes(finding.finding_id)).map((finding, index) => {
    const risk = current ? findingRisk(finding) : null
    const executionError = aiExecutionError(finding)
    const invalidResult = executionError === 'invalid_sdk_item'
    const advisory = review.advisories[finding.finding_id]
    const hasReviewRefs = Boolean(finding.evidence_refs?.length)
    const evidence = reviewEvidenceRows(hasReviewRefs ? finding.evidence_refs : finding.evidence, current ? documents : [])
    const candidateEvidence = reviewEvidenceRows(finding.candidate_reference?.evidence, current ? documents : [])
    const evidenceRows = [...evidence, ...candidateEvidence.map(row => ({ ...row, text: `待核实：${row.text}` }))]
    const sourceNotes = [...new Set(evidenceRows.map(row => row.sourceNote).filter(Boolean))]
    const conclusion = invalidResult ? '' : finding.reason?.trim() || finding.why?.trim() || ''
    const notes = [...new Set([finding.risk_reason, invalidResult ? undefined : finding.why,
      ...(Array.isArray(finding.reminder) ? finding.reminder : [finding.reminder]), finding.suggestion]
      .map(value => value?.trim()).filter((value): value is string => Boolean(value && value !== conclusion)))]
    const diagnostics = finding.c1_review?.analysis_diagnostics ?? []
    const canResolve = canReview && current && finding.requires_resolution
      && !finding.resolution_blocked_reason
    const renderEvidence = (rows: ReturnType<typeof reviewEvidenceRows>) => <Table
      className="review-evidence-table" size="small" pagination={false}
      dataSource={rows.map((row, index) => ({ ...row, key: index }))}
      columns={[
        { title: '比较依据', dataIndex: 'text' },
        { title: '看原文', width: 110, render: (_, row) => row.source?.pdf_file
          ? <Button type="link" size="small" title={validReviewLocation(row.source) ? `第 ${row.source.page} 页` : '可打开原件，当前引用无法框定位'}
              onClick={() => onLocate?.(row.source)}>查看原文</Button>
          : <Typography.Text type="secondary">无法定位</Typography.Text> },
      ]} />
    return {
      key: finding.finding_id,
      label: <Space wrap>
        {risk && <Tag className={`rule-risk-tag risk-${risk}`} title="本项审核风险">{riskLabel[risk]}</Tag>}
        {current && findingNotApplicable(finding) && <Tag>不适用</Tag>}
        {(!inline || review.findings.length > 1) && <>
          <Typography.Text strong>{finding.rule_name}</Typography.Text>
          {!compact && <Typography.Text type="secondary">{finding.dimension}</Typography.Text>}
        </>}
      </Space>,
      children: <Space id={`business-finding-${finding.finding_id}`} direction="vertical" size={8} style={{ width: '100%' }}>
        {executionError && <Alert type="warning" showIcon banner className="review-compact-alert"
          message={<span>AI 执行失败，本项暂无完整结果<span className="review-compact-alert-hint"><details><summary>查看执行说明</summary>{invalidResult ? 'AI 返回的结果不完整，请重新审核本项。' : executionError}</details></span></span>} />}
        {current && !risk && !executionError && !findingNotApplicable(finding) && !isParsingDiagnostic(finding)
          && <Typography.Text type="secondary">本项风险尚未评定。</Typography.Text>}
        {conclusion && <Typography.Paragraph className="review-finding-conclusion">{explain(conclusion)}</Typography.Paragraph>}
        {index === 0 && comparisonTable}
        {!hasComparisonTable && evidenceRows.length > 0 && renderEvidence(evidenceRows)}
        {!hasComparisonTable && !evidenceRows.length
          && <Typography.Text type="secondary">本项未提供可定位的字段依据。</Typography.Text>}
        <RuleDataSources key={`${review.run_id}:${finding.finding_id}`} finding={finding} />
        {finding.completion_blocked_reason && <div className="review-blocking-note">{finding.completion_blocked_reason}</div>}
        {finding.resolution_blocked_reason && finding.resolution_blocked_reason !== finding.completion_blocked_reason
          && <div className="review-blocking-note">{finding.resolution_blocked_reason}</div>}
        {((hasComparisonTable && evidenceRows.length > 0) || sourceNotes.length > 0 || notes.length > 0 || diagnostics.length > 0 || finding.business_conflict || finding.candidate_reference || advisory) &&
          <details className="review-finding-details">
            <summary>完整分析与提醒</summary>
            {hasComparisonTable && evidenceRows.length > 0 && renderEvidence(evidenceRows)}
            {sourceNotes.map(text => <p key={text}>{text}</p>)}
            {notes.map(text => <p key={text}>{explain(text)}</p>)}
            {finding.business_conflict && <p>规则原文存在口径冲突，需结合适用口径核实。</p>}
            {finding.candidate_reference && <p>{explain(`${finding.candidate_reference.why || ''} ${finding.candidate_reference.notice || ''}`)}</p>}
            {advisory && <details><summary>此前的AI参考意见</summary>
              <p>{explain(advisory.full_answer || advisory.answer || 'AI参考服务未返回意见。')}</p>
              <Typography.Text type="secondary">参考意见不构成审批结论。</Typography.Text>
              {advisory.citations?.map((citation, index) => <p key={index}>{citation.label || citation.source}
                {citation.page ? ` · 第 ${citation.page} 页` : ''} {citation.detail}</p>)}
            </details>}
            {diagnostics.length > 0 && <details><summary>执行与引用说明</summary>
              {diagnostics.map((item, index) => <p key={index}>{item.message}</p>)}
            </details>}
          </details>}
        {finding.pending_review && <Typography.Text type="warning">材料已修改，本项待重新审核。</Typography.Text>}
        {canReview && !isParsingDiagnostic(finding) && <>
          <Input.TextArea aria-label="补充本项信息" rows={2} maxLength={8000}
            value={supplementalNotes[finding.finding_id] ?? ''}
            placeholder="补充本项信息（可选），将随本项重新审核交给AI判断，不修改全局规则"
            disabled={acting || executing || preparing}
            onChange={event => onSupplementalNoteChange
              ? onSupplementalNoteChange(finding.finding_id, event.target.value)
              : setLocalSupplementalNotes(notes => ({ ...notes, [finding.finding_id]: event.target.value }))} />
          <Space wrap>
            {canResolve && <Button size="small" danger={finding.status === 'fail'} icon={<CheckOutlined />}
              disabled={acting || executing || preparing}
              onClick={() => { setResolving(finding); setResolutionRunId(review.run_id ?? null); setReason(finding.resolution?.reason ?? '') }}>
              {finding.resolution ? '修改处置' : finding.status === 'fail' ? '登记例外审批' : '确认已核实'}</Button>}
            <Button size="small" icon={<ReloadOutlined />} title="使用当前材料及补充信息重新审核本项"
              loading={acting} disabled={acting || executing || preparing} onClick={() => void runReview(finding.finding_id)}>
              重新审核本项</Button>
          </Space>
        </>}
        {finding.supplemental_info && <details className="review-finding-details"><summary>本次补充信息</summary><p>{finding.supplemental_info}</p></details>}
        {finding.resolution && <details className="review-finding-details">
          <summary>已登记处置 · 查看记录</summary>
          <p>{finding.resolution.actor_name} · {finding.resolution.recorded_at} · {finding.resolution.reason || '未填写理由'}</p>
        </details>}
      </Space>,
    }
  })

  const resolutionEditor = resolving && <Card size="small" title={resolving.resolution ? '修改已登记处置' : resolving.status === 'fail' ? '登记例外审批' : '确认人工核实'} style={{ marginTop: 12 }}>
    {!canSaveResolution && <Alert type="warning" showIcon style={{ marginBottom: 8 }}
      message="审核版本或处置状态已更新，旧理由草稿未提交；请核对当前结果后重新打开处置。" />}
    <Typography.Paragraph>{resolving.rule_name}：{aiExecutionError(resolving) === 'invalid_sdk_item'
      ? 'AI 返回的结果不完整，请重新审核本项。' : resolving.why}</Typography.Paragraph>
    <Input.TextArea value={reason} rows={3} maxLength={2000} disabled={acting} placeholder="处置理由（可空）" onChange={(event) => setReason(event.target.value)} />
    <Space style={{ marginTop: 8 }}>
      <Button type="primary" loading={acting} disabled={!canSaveResolution || acting || executing || preparing} onClick={() => void submit()}>保存处置</Button>
      <Button onClick={() => setResolving(null)}>取消</Button>
    </Space>
  </Card>

  return <div>
    {!inline && !hideExecution && canReview && !executing && !preparing && review.run_id && <div className="review-primary-action">
      {!current && <Typography.Text type="warning">材料已修改，原审核结果待更新。 </Typography.Text>}
      <Space><Button loading={acting} disabled={acting} onClick={() => void runReview(undefined, 'affected')}>重审受影响项</Button>
        <Button loading={acting} disabled={acting} onClick={() => void runReview(undefined, 'all')}>全部重新审核</Button></Space>
    </div>}
    {!inline && !hideExecution && !executing && (review.updated_rule_ids?.length ?? 0) > 0 &&
      <div className="review-primary-action"><Typography.Text type="secondary">
        有{review.updated_rule_ids!.length}项规则已更新，可重新审核对应项</Typography.Text>
        {canReview && <Button type="link" size="small" loading={acting} onClick={() => void runReview()}>重新审核更新项</Button>}
      </div>}
    {(() => {
      const showRetry = !inline && !hideExecution && canReview && !executing && !preparing && (review.execution
        ? retryable || (!current && review.execution.status === 'completed')
        : !current || retryable || ['pending', 'not_run'].includes(modelStatus) || review.status === 'not_run')
      if (!showRetry) return null
      const label = retryable ? '重试审核' : '开始初审'
      // When a slot is provided (parent lays out the 审核要点 heading row), render a small link there.
      if (retrySlotId && retrySlotEl) {
        return createPortal(
          <Button type="link" size="small" icon={<ReloadOutlined />} loading={acting}
            disabled={acting} onClick={() => void runReview()} className="review-retry-link">{label}</Button>,
          retrySlotEl)
      }
      return <div className="review-primary-action"><Button type="primary" icon={<ReloadOutlined />} loading={acting}
        disabled={acting} onClick={() => void runReview()}>{label}</Button></div>
    })()}
    {!inline && !hideExecution && <>
      {!statusHandledByParent && review.execution && ['queued', 'running', 'failed', 'interrupted'].includes(review.execution.status) && <Alert
        style={{ marginBottom: 12 }} showIcon banner className="review-compact-alert" type={executing ? 'info' : 'warning'}
        message={<span>{executing ? '审核处理中，完成后自动更新。' : '审核执行未完成，已有材料与结果已保留。'}
          {review.execution.detail && <span className="review-compact-alert-hint">{review.execution.detail}</span>}</span>} />}
      {preparing && review.execution?.retryable && <Alert style={{ marginBottom: 12 }} type="warning" showIcon banner className="review-compact-alert"
        message="任务与原件已保留，请经办人在我的待办处理记录中重试当前步骤，无需重新上传。" />}
      {!executing && (review.status === 'not_run' || (modelStatus === 'pending' && !review.execution)) && <Alert
        type="info" showIcon banner className="review-compact-alert" style={{ marginBottom: 12 }}
        message={<span>本任务尚未生成当前业务审核结果<span className="review-compact-alert-hint">刷新只读取已有结果；开始初审会执行审核。</span></span>} />}
      {!executing && review.status !== 'not_run' && !['failed', 'interrupted'].includes(review.execution?.status ?? '') &&
        (['unknown', 'failed', 'error', 'interrupted', 'not_configured'].includes(modelStatus) || executionFailures > 0) && <Alert
          type="warning" showIcon banner className="review-compact-alert" style={{ marginBottom: 12 }}
          message={<span>{executionFailures > 0 ? `${executionFailures} 项 AI 执行失败，已有结果已保留` : '审核尚未取得完整结果'}
            <span className="review-compact-alert-hint">{review.decision_model.reason || '请查看未完成项；必要时重试审核。'}</span></span>} />}
      {!statusHandledByParent && review.status !== 'not_run' && !current && <Alert
        type="warning" showIcon banner className="review-compact-alert" style={{ marginBottom: 12 }}
        message="当前展示为旧版结果，此版本尚无有效审核结论。" />}
    </>}
    {items.length ? inline
      ? <Space direction="vertical" size={12} style={{ width: '100%' }}>
        {items.map(item => <section className="business-review-inline-finding" key={item.key} style={{ width: '100%' }}>
          {items.length > 1 && item.label}
          {item.children}
          {resolving?.finding_id === item.key && resolutionEditor}
        </section>)}
      </Space>
      : <Collapse items={items} activeKey={activeKeys} onChange={keys => setActiveKeys(typeof keys === 'string' ? [keys] : keys)} />
      : findingIds === undefined && <Empty description="暂无业务审核项" />}
    {!inline && resolutionEditor}
  </div>
}
