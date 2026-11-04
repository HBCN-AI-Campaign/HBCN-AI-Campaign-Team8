import { useEffect, useRef, useState } from 'react'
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
  Tag,
  Typography,
} from 'antd'
import { CheckOutlined, QuestionCircleOutlined, ReloadOutlined } from '@ant-design/icons'
import { api } from '@/api'
import type { BusinessReviewFinding, BusinessReviewRun, FieldSource } from '@/types'
import { reviewEvidenceRows, validReviewLocation, type EvidenceDocument } from './reviewEvidence'
import { findingNeedsAction } from './reviewSnapshot'
import { aiExecutionError, findingRisk } from './reviewRisk'
import { ruleBaseRisk } from './ruleBaseRisk'

const statusLabel: Record<BusinessReviewFinding['status'], string> = {
  pass: '通过',
  fail: '不一致',
  needs_review: '待人工核实',
  not_applicable: '不适用',
}

const statusColor: Record<BusinessReviewFinding['status'], string> = {
  pass: 'success',
  fail: 'error',
  needs_review: 'warning',
  not_applicable: 'default',
}

const riskLabel: Record<NonNullable<BusinessReviewFinding['risk_level']>, string> = {
  high: '高风险', medium: '中风险', low: '低风险',
}

function shortAdvice(value: string): string {
  const sentences = value.match(/[^。！？.!?]+[。！？.!?]?/g) ?? [value]
  return sentences.slice(0, 2).join('').trim()
}

function evidenceText(value: string): string {
  return value.replace(/(?:^|[；;]\s*)(?:doc_code|doc_id|field_key|type_code|pdf_file|page|bbox|confidence|method)\s*[:：][^；;]*/gi, '')
    .replace(/^text\s*[:：]\s*/i, '').trim()
}

function sameEvidenceSource(source: FieldSource | null, existing: FieldSource): boolean {
  if (!source) return false
  const sameDocument = source.doc_id != null && existing.doc_id != null
    ? source.doc_id === existing.doc_id
    : source.pdf_file && existing.pdf_file
      ? source.pdf_file === existing.pdf_file
      : Boolean(source.doc_code && source.doc_code === existing.doc_code)
  if (!sameDocument) return false
  if (source.field_key && existing.field_key && source.field_key === existing.field_key) return true
  return source.page != null && source.page === existing.page
    && Array.isArray(source.bbox) && source.bbox.length === 4
    && Array.isArray(existing.bbox) && source.bbox.every((value, index) => value === existing.bbox![index])
}

interface Props {
  code: string
  findingIds?: string[]
  inline?: boolean
  existingSources?: FieldSource[]
  focusFindingId?: string | null
  review: BusinessReviewRun | null
  loading: boolean
  onRefresh: (silent?: boolean, afterChange?: boolean) => Promise<BusinessReviewRun | null>
  canReview: boolean
  documents?: EvidenceDocument[]
  onLocate?: (source?: FieldSource | null) => void
  onReviewChanged: (review: BusinessReviewRun) => void
  onProcessingFinished?: () => Promise<void>
}

export default function BusinessReviewPanel({ code, findingIds, inline = false, existingSources = [], focusFindingId, review, loading, onRefresh, canReview, documents = [], onLocate, onReviewChanged, onProcessingFinished }: Props) {
  const { message } = App.useApp()
  const [acting, setActing] = useState(false)
  const [resolving, setResolving] = useState<BusinessReviewFinding | null>(null)
  const [reason, setReason] = useState('')
  const defaultQuestion = '请依据本项规则原文和材料证据，区分可确定结论与待人工核实内容。'
  const [questions, setQuestions] = useState<Record<string, string>>({})
  const [expandedAnswers, setExpandedAnswers] = useState<Record<string, boolean>>({})
  const [expandedEvidence, setExpandedEvidence] = useState<Record<string, boolean>>({})
  const [activeKeys, setActiveKeys] = useState<string[]>([])
  useEffect(() => { setActiveKeys([]) }, [code, review?.run_id])
  useEffect(() => {
    if (focusFindingId && review?.findings.some(finding => finding.finding_id === focusFindingId)) {
      setActiveKeys(keys => keys.includes(focusFindingId) ? keys : [...keys, focusFindingId])
    }
  }, [focusFindingId, code, review?.run_id])
  const generation = useRef(0)
  useEffect(() => {
    setResolving(null); setReason(''); setQuestions({}); setExpandedAnswers({}); setExpandedEvidence({}); setActing(false)
    return () => { generation.current += 1 }
  }, [code])

  const runReview = async () => {
    if (acting) return
    const current = generation.current
    const startedRunId = review?.run_id ?? null
    setActing(true)
    message.info('已提交审核请求，请等待返回；勿重复提交')
    try {
      const next = await api.runBusinessReview(code)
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

  const submit = async () => {
    if (!resolving) return
    const current = generation.current
    setActing(true)
    try {
      const action = resolving.status === 'fail' ? 'approve_exception' : 'acknowledge'
      const next = await api.resolveBusinessReview(code, resolving.finding_id, action, reason.trim())
      if (current !== generation.current) return
      onReviewChanged(next)
      message.success('审核处置和理由已记录')
      setResolving(null)
    } catch {
      // The shared API interceptor displays the server error.
    } finally {
      if (current === generation.current) setActing(false)
    }
  }

  const askAdvice = async (finding: BusinessReviewFinding) => {
    const prompt = (questions[finding.finding_id] ?? defaultQuestion).trim()
    if (!prompt) return
    const current = generation.current
    setActing(true)
    try {
      await api.businessReviewAdvice(code, finding.finding_id, prompt)
      if (current !== generation.current) return
      const snapshot = await onRefresh(false, true)
      if (current !== generation.current) return
      if (!snapshot) return
      message.success('AI 参考意见已更新；该意见不构成审批结论')
    } catch {
      // The shared API interceptor displays the server error.
    } finally {
      if (current === generation.current) setActing(false)
    }
  }

  if (loading) return <Spin />
  if (!review) return <Alert type="error" showIcon message="业务审核结果暂不可用"
    action={<Button onClick={() => void onRefresh()}>刷新审核状态</Button>} />

  const current = review.is_current
  const pending = review.findings.filter(findingNeedsAction).length
  const executionFailures = review.findings.filter(finding => aiExecutionError(finding)).length
  const parsingDiagnostics = review.findings.filter(finding => finding.rule_id === 'PARSING_READY').length
  const modelStatus = review.decision_model.status
  const executing = ['queued', 'running'].includes(review.execution?.status ?? '')
  const preparing = ['parse', 'submit'].includes(review.execution?.stage ?? '')
  const retryable = review.execution ? review.execution.retryable
    : current && (review.retryable ?? (['partial', 'failed', 'error', 'interrupted', 'unknown'].includes(modelStatus) || executionFailures > 0))
  const modelStatusText: Record<string, string> = {
    not_run: '此版本尚无AI审核结果',
    pending: '此版本尚无AI审核结果',
    unknown: '结果未知，待核实',
    failed: 'AI 请求失败',
    error: 'AI 请求失败',
    interrupted: 'AI 处理已中断',
    configured: '已配置',
    not_configured: '未配置',
    completed: 'AI 节点已完成',
    partial: 'AI 已执行，部分结果待核实',
    awaiting_review: 'AI 已执行，等待人工复核',
    no_eligible_nodes: '本轮没有适用 AI 节点',
  }
  const modelStatusColor: Record<string, string> = {
    configured: 'blue', completed: 'success', partial: 'processing', awaiting_review: 'warning',
    no_eligible_nodes: 'default', not_configured: 'default',
  }
  const statusLabelText = review.status === 'not_run'
    ? '尚未运行审核'
    : !current
      ? '材料已变更，结论失效'
      : pending
        ? `${pending} 项待处置`
        : '审核项已处理'
  const statusColorName = review.status === 'not_run' ? 'default' : current ? (pending ? 'warning' : 'success') : 'error'
  const items = review.findings.filter(finding => !findingIds || findingIds.includes(finding.finding_id)).map((finding) => {
    const aiRisk = current ? findingRisk(finding) : null
    const risk = aiRisk ?? ruleBaseRisk(finding.rule_id)
    const advisory = review.advisories[finding.finding_id]
    const hasReviewRefs = Boolean(finding.evidence_refs?.length)
    const evidence = reviewEvidenceRows(hasReviewRefs ? finding.evidence_refs : finding.evidence, current ? documents : [])
      .filter(line => !existingSources.some(source => sameEvidenceSource(line.source, source)))
    const candidateEvidence = reviewEvidenceRows(finding.candidate_reference?.evidence, current ? documents : [])
      .filter(line => !existingSources.some(source => sameEvidenceSource(line.source, source)))
    const explanation = finding.risk_reason?.trim() || finding.reason?.trim() || finding.why?.trim() || ''
    const reminders = (Array.isArray(finding.reminder) ? finding.reminder : [finding.reminder])
      .map(value => value?.trim()).filter((value): value is string => Boolean(value && value !== explanation))
    const extraEvidence = evidence.length > 0 || candidateEvidence.length > 0
    return {
      key: finding.finding_id,
      label: <Space wrap>
        <Tag color={statusColor[finding.status]} className={risk
          ? `rule-risk-tag risk-${risk}` : 'rule-risk-pending'}
          title={aiRisk ? '本次 AI 风险等级' : risk ? '规则基准等级；本项暂无有效的本次 AI 风险等级' : '风险等级待判定'}>
          {aiExecutionError(finding) ? 'AI执行失败' : statusLabel[finding.status]} · {risk ? riskLabel[risk] : '风险待判定'}
        </Tag>
        {(!inline || review.findings.length > 1) && <>
          <Typography.Text strong>{finding.rule_name}</Typography.Text>
          <Typography.Text code>{finding.rule_id}</Typography.Text>
          <Typography.Text type="secondary">{finding.dimension}</Typography.Text>
        </>}
      </Space>,
      children: <Space id={`business-finding-${finding.finding_id}`} direction="vertical" size={8} style={{ width: '100%' }}>
        {explanation && <div className="rule-risk-reason">
          <strong>AI 风险理由：</strong>{explanation}
        </div>}
        {reminders.length > 0 && <Alert type="warning" showIcon message="人工提醒" description={reminders.join('；')} />}
        {finding.business_conflict && <Typography.Text type="warning">规则原文存在口径冲突</Typography.Text>}
        {finding.suggestion?.trim() && finding.suggestion.trim() !== explanation && !reminders.includes(finding.suggestion.trim())
          && <Typography.Text type="secondary">处理建议：{finding.suggestion}</Typography.Text>}
        {finding.completion_blocked_reason && <Alert type="warning" showIcon
          message={finding.completion_blocked_reason} />}
        {finding.resolution_blocked_reason && finding.resolution_blocked_reason !== finding.completion_blocked_reason
          && <Typography.Text type="secondary">处置限制：{finding.resolution_blocked_reason}</Typography.Text>}
        {!extraEvidence && existingSources.length === 0 && <Typography.Text type="secondary">本项未提供材料证据，无法定位。</Typography.Text>}
        {extraEvidence && <div>
          <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setExpandedEvidence(value => ({
            ...value, [finding.finding_id]: !value[finding.finding_id],
          }))}>{expandedEvidence[finding.finding_id] ? '收起证据' : '查看补充证据'}</Button>
          {expandedEvidence[finding.finding_id] && <Space direction="vertical" size={4} style={{ width: '100%' }}>
          {evidence.map((line, index) => <Space key={index} wrap>
            <span>{evidenceText(line.text)}</span>
            <Typography.Text type="secondary">{validReviewLocation(line.source) ? `第 ${line.source!.page} 页` : '无法定位原文'}</Typography.Text>
            {line.source?.pdf_file && <Button
              type="link"
              size="small"
              onClick={() => onLocate?.(line.source)}
            >{validReviewLocation(line.source) ? "定位原文" : "查看原件（无法定位）"}</Button>}
          </Space>)}
        {candidateEvidence.length > 0 && finding.candidate_reference && <Alert type="warning"
          message={`待核实的文字比对：${finding.candidate_reference.why}`}
          description={<Space direction="vertical">
            <Typography.Text>{finding.candidate_reference.notice}</Typography.Text>
            {candidateEvidence.map((line, index) => <Space key={index} wrap>
              <span>{evidenceText(line.text)}</span>
              <Typography.Text type="secondary">{validReviewLocation(line.source) ? `第 ${line.source!.page} 页` : '无法定位原文'}</Typography.Text>
            {line.source?.pdf_file && <Button type="link" size="small" onClick={() => onLocate?.(line.source)}>{validReviewLocation(line.source) ? "查看比对原文" : "查看比对原件（无法定位）"}</Button>}
            </Space>)}
          </Space>} />}
          </Space>}
        </div>}
        {finding.resolution && <Alert
          type="info"
          showIcon
          message={`${finding.resolution.actor_name}：${finding.resolution.reason || '（未填写理由，仅记录处置人）'}`}
        />}
        {advisory && <Alert
          type={advisory.status === 'available' ? 'info' : 'warning'}
          showIcon
          message={advisory.status === 'available' ? 'AI 参考意见，不构成审批结论' : 'AI 参考服务不可用'}
          description={<>
            {advisory.answer && <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 4 }}>{shortAdvice(advisory.answer)}</Typography.Paragraph>}
            {advisory.answer_source === 'system_finding' && <Typography.Text type="secondary">系统规则摘要，不是 AI 调用结果。</Typography.Text>}
            {advisory.full_answer && advisory.full_answer !== advisory.answer && <>
              <Button type="link" size="small" style={{ paddingInline: 0 }} onClick={() => setExpandedAnswers((value) => ({
                ...value, [finding.finding_id]: !value[finding.finding_id],
              }))}>{expandedAnswers[finding.finding_id] ? '收起完整意见' : '展开完整意见'}</Button>
              {expandedAnswers[finding.finding_id] && <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginTop: 4 }}>{advisory.full_answer}</Typography.Paragraph>}
            </>}
            {advisory.citations?.map((citation, index) => <div key={`${citation.id ?? 'cite'}-${index}`}>
              [{citation.id ?? `E${index + 1}`}] {citation.label ?? citation.source ?? '材料证据'}
              {citation.page ? ` · 第 ${citation.page} 页` : ''}
              {citation.detail ? ` · ${citation.detail}` : ''}
            </div>)}
          </>}
        />}
        {canReview && current && ((finding.requires_resolution && !finding.resolution) || finding.business_conflict) && <div style={{ display: 'flex', alignItems: 'flex-start', gap: 6, flexWrap: 'wrap', width: '100%' }}>
          <div style={{ flex: '1 1 360px', minWidth: 0 }}>
          <Input.TextArea
            size="small"
            aria-label={`向AI提问：${finding.rule_name}`}
            value={questions[finding.finding_id] ?? defaultQuestion}
            autoSize={{ minRows: 1, maxRows: 3 }}
            style={{ fontSize: 12, lineHeight: '20px', padding: '1px 6px' }}
            maxLength={2000}
            placeholder="针对本项规则提问；AI意见会保留引用，不改变审核结论"
            onChange={(event) => setQuestions((value) => ({ ...value, [finding.finding_id]: event.target.value }))}
          />
          </div>
          <Space size={6} wrap>
          <Button size="small" style={{ height: 24, paddingInline: 8, fontSize: 12 }} icon={<QuestionCircleOutlined />} loading={acting} disabled={acting || !(questions[finding.finding_id] ?? defaultQuestion).trim()}
            onClick={() => void askAdvice(finding)}>请求 AI 参考</Button>
          {finding.requires_resolution && !finding.resolution && !finding.resolution_blocked_reason && <Button
            size="small"
            style={{ height: 24, paddingInline: 8, fontSize: 12 }}
            type={finding.status === 'fail' ? 'default' : 'primary'}
            danger={finding.status === 'fail'}
            icon={<CheckOutlined />}
            onClick={() => { setResolving(finding); setReason('') }}
          >{finding.status === 'fail' ? '登记例外审批' : '确认已核实'}</Button>}
          </Space>
        </div>}
      </Space>,
    }
  })

  const resolutionEditor = resolving && <Card size="small" title={resolving.status === 'fail' ? '登记例外审批' : '确认人工核实'} style={{ marginTop: 12 }}>
    <Typography.Paragraph>{resolving.rule_name}：{resolving.why}</Typography.Paragraph>
    <Input.TextArea value={reason} rows={3} maxLength={2000} placeholder="填写核实依据或例外审批理由" onChange={(event) => setReason(event.target.value)} />
    <Space style={{ marginTop: 8 }}>
      <Button type="primary" loading={acting} onClick={() => void submit()}>保存处置</Button>
      <Button onClick={() => setResolving(null)}>取消</Button>
    </Space>
  </Card>

  return <div>
    {!inline && <>
    {review.execution && <Alert style={{ marginBottom: 12 }} showIcon
      type={['failed', 'interrupted'].includes(review.execution.status) ? 'warning' : 'info'}
      message={current && review.execution.status === 'failed' && review.execution.stage === 'review' && executionFailures > 0
        ? `审核执行：${executionFailures} 项 AI 执行失败，已有结果已保存`
        : `${{ parse: '解析执行', submit: '保存解析结果', review: '审核执行', refresh: '更新解析' }[review.execution.stage]}：${{ queued: '排队中', running: '处理中', completed: '已结束', failed: '失败', interrupted: '已中断' }[review.execution.status]}`}
      description={review.execution.detail || '执行状态来自服务器队列；执行结束不代表业务审核通过。'} />}
    {preparing && review.execution?.retryable && <Alert style={{ marginBottom: 12 }} type="warning" showIcon
      message="任务与原件已保留，请经办人在我的待办处理记录中重试当前步骤，无需重新上传。" />}
    <Typography.Paragraph type="secondary">审核批次：{review.run_id ?? "未提供"} · {current ? "当前材料版本" : "历史材料版本"}</Typography.Paragraph>
    <Space wrap style={{ marginBottom: 12 }}>
      <Tag color={statusColorName}>{statusLabelText}</Tag>
      <Typography.Text type="secondary">
        检查项 {review.findings.length} · 待处置 {pending} · AI 已执行 {review.decision_model.executed_nodes ?? 0} · 明确结论 {review.decision_model.decided_nodes ?? 0} · 未核实参考 {review.decision_model.provisional_nodes ?? 0}
      </Typography.Text>
      <Typography.Text type="secondary">其中 AI执行失败 {executionFailures} 项 · 识别诊断 {parsingDiagnostics} 项；技术失败不等于材料缺口。</Typography.Text>
      <Tag color={modelStatusColor[modelStatus] ?? 'default'}>
        AI审核：{modelStatusText[modelStatus] ?? modelStatus}
      </Tag>
      {canReview && !executing && !preparing && (review.execution
        ? retryable || (!current && review.execution.status === 'completed')
        : !current || retryable || ['pending', 'not_run'].includes(modelStatus) || review.status === 'not_run') && <Button icon={<ReloadOutlined />} loading={acting} disabled={acting} onClick={() => void runReview()}>
        {retryable ? '重试审核' : '开始初审'}
      </Button>}
    </Space>
    {modelStatus === 'pending' && !review.execution && <Alert
      type="info"
      showIcon
      style={{ marginBottom: 12 }}
      message="此版本尚无AI审核结果"
      description="当前未提供正在处理的状态。刷新仅查看已有结果；开始初审会处理字段并执行规则审核。"
    />}
    {(modelStatus === 'unknown' || modelStatus === 'failed' || modelStatus === 'error' || modelStatus === 'interrupted' || review.decision_model.reason) && review.status !== 'not_run' && modelStatus !== 'pending' && <Alert
      type={modelStatus === 'failed' || modelStatus === 'error' || modelStatus === 'interrupted' ? 'warning' : 'info'}
      showIcon
      style={{ marginBottom: 12 }}
      message={modelStatusText[modelStatus] ?? 'AI 结果待核实'}
      description={review.decision_model.reason || '当前没有形成正式 AI 判定；保留未知结果，不将其视为字段不通过。'}
    />}
    {review.status !== 'not_run' && modelStatus === 'not_configured' && <Alert
      type="warning"
      showIcon
      style={{ marginBottom: 12 }}
      message="第二层决策模型尚未配置；本轮没有模型置信度结论。AI 参考意见不会自动改变审核结果。"
    />}
    {(modelStatus === 'partial' || modelStatus === 'awaiting_review') && <Alert
      type="info"
      showIcon
      style={{ marginBottom: 12 }}
      message={modelStatusText[modelStatus]}
      description={[
        review.decision_model.executed_nodes != null && `已执行 ${review.decision_model.executed_nodes} 个节点`,
        review.decision_model.decided_nodes != null && `已形成 ${review.decision_model.decided_nodes} 个结论`,
        review.decision_model.unknown_nodes != null && `待核实 ${review.decision_model.unknown_nodes} 个节点（技术失败见上方分项计数）`,
      ].filter(Boolean).join('；') || '具体节点状态见各条规则与待处理事项。'}
    />}
    {modelStatus === 'no_eligible_nodes' && <Alert
      type="info"
      showIcon
      style={{ marginBottom: 12 }}
      message="本轮没有适用的自动 AI 节点"
      description="规则仍已执行；不适用、证据不足或未满足路由条件的项目会保留在规则和待处理事项中。"
    />}
    {review.status === 'not_run' && <Alert
      type="info"
      showIcon
      style={{ marginBottom: 12 }}
      message="本任务尚未生成业务审核版本"
      description="此版本尚无AI审核结果，也未提供正在处理的状态；不将缺少结果视为通过。"
    />}
    {review.status !== 'not_run' && !current && <Alert
      type="error"
      showIcon
      style={{ marginBottom: 12 }}
      message="当前展示为旧版结果，此版本尚无有效审核结论。"
    />}
    </>}
    {items.length ? inline
      ? <Space direction="vertical" size={12} style={{ width: '100%' }}>
        {items.map(item => <section className="business-review-inline-finding" key={item.key} style={{ width: '100%' }}>
          {item.children}
          {resolving?.finding_id === item.key && resolutionEditor}
        </section>)}
      </Space>
      : <Collapse items={items} activeKey={activeKeys} onChange={keys => setActiveKeys(typeof keys === 'string' ? [keys] : keys)} />
      : findingIds === undefined && <Empty description="暂无业务审核项" />}
    {!inline && resolutionEditor}
  </div>
}
