import { useCallback, useEffect, useRef, useState } from 'react'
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

function aiExecutionError(finding: BusinessReviewFinding): string | undefined {
  const error = finding.c1_review?.service_error
  return typeof error === 'string' && error.length > 0 ? error : undefined
}

function shortAdvice(value: string): string {
  const sentences = value.match(/[^。！？.!?]+[。！？.!?]?/g) ?? [value]
  return sentences.slice(0, 2).join('').trim()
}

interface Props {
  code: string
  refreshKey?: number
  canReview: boolean
  documents?: EvidenceDocument[]
  onLocate?: (source?: FieldSource | null) => void
  onReviewChanged?: (review: BusinessReviewRun) => void
  onProcessingFinished?: () => Promise<void>
}

export default function BusinessReviewPanel({ code, refreshKey = 0, canReview, documents = [], onLocate, onReviewChanged, onProcessingFinished }: Props) {
  const { message } = App.useApp()
  const [review, setReview] = useState<BusinessReviewRun | null>(null)
  const [loading, setLoading] = useState(true)
  const [acting, setActing] = useState(false)
  const [resolving, setResolving] = useState<BusinessReviewFinding | null>(null)
  const [reason, setReason] = useState('')
  const defaultQuestion = '请依据本项规则原文和材料证据，区分可确定结论与待人工核实内容。'
  const [questions, setQuestions] = useState<Record<string, string>>({})
  const [expandedAnswers, setExpandedAnswers] = useState<Record<string, boolean>>({})
  const readVersion = useRef(0)
  const notifyReview = useRef(onReviewChanged)
  notifyReview.current = onReviewChanged

  const applyReview = (next: BusinessReviewRun) => {
    readVersion.current += 1
    setLoading(false)
    setReview(next)
    onReviewChanged?.(next)
  }

  const load = useCallback(async () => {
    const requestVersion = ++readVersion.current
    setLoading(true)
    try {
      const next = await api.businessReview(code)
      if (requestVersion !== readVersion.current) return
      setReview(next)
      notifyReview.current?.(next)
    } catch {
      if (requestVersion === readVersion.current) setReview(null)
    } finally {
      if (requestVersion === readVersion.current) setLoading(false)
    }
  }, [code, refreshKey])

  useEffect(() => {
    void load()
    return () => { readVersion.current += 1 }
  }, [load])

  const runReview = async () => {
    if (acting) return
    const startedRunId = review?.run_id ?? null
    setActing(true)
    message.info('智能审核正在处理，请勿重复提交')
    try {
      applyReview(await api.runBusinessReview(code))
      message.success('已读取本次初审结果')
    } catch {
      // The POST may time out after the backend has already persisted a run.
      // Read the current snapshot only; never retry the mutating POST here.
      let recovered: BusinessReviewRun | null = null
      let newRun: BusinessReviewRun | null = null
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          const snapshot = await api.businessReview(code)
          recovered = snapshot
          const isNewRun = snapshot.run_id != null && snapshot.run_id !== startedRunId
          if (isNewRun && snapshot.decision_model.status !== 'pending') {
            newRun = snapshot
            break
          }
        } catch {
          // Keep the last known snapshot and try the bounded read once more.
        }
        await new Promise((resolve) => window.setTimeout(resolve, 1000))
      }
      if (newRun) {
        applyReview(newRun)
        message.warning('请求响应超时，已读取本次新的审核结果；未重复提交审核')
      } else if (recovered) {
        applyReview(recovered)
        message.warning('仍显示上轮审核结果，本次审核完成待确认；未重复提交审核')
      } else {
        message.warning('审核请求未返回，当前结果未改变；请稍后刷新查看')
      }
    } finally {
      await onProcessingFinished?.().catch(() => {}) // Read snapshots only; never repeat the POST.
      setActing(false)
    }
  }

  const submit = async () => {
    if (!resolving) return
    setActing(true)
    try {
      const action = resolving.status === 'fail' ? 'approve_exception' : 'acknowledge'
      applyReview(await api.resolveBusinessReview(code, resolving.finding_id, action, reason.trim()))
      message.success('审核处置和理由已记录')
      setResolving(null)
    } catch {
      // The shared API interceptor displays the server error.
    } finally {
      setActing(false)
    }
  }

  const askAdvice = async (finding: BusinessReviewFinding) => {
    const prompt = (questions[finding.finding_id] ?? defaultQuestion).trim()
    if (!prompt) return
    setActing(true)
    try {
      await api.businessReviewAdvice(code, finding.finding_id, prompt)
      applyReview(await api.businessReview(code))
      message.success('AI 参考意见已更新；该意见不构成审批结论')
    } catch {
      // The shared API interceptor displays the server error.
    } finally {
      setActing(false)
    }
  }

  if (loading) return <Spin />
  if (!review) return <Alert type="error" showIcon message="业务审核结果暂不可用" />

  const current = review.is_current
  const pending = review.findings.filter((finding) => finding.completion_blocked_reason || (finding.requires_resolution && !finding.resolution)).length
  const executionFailures = review.findings.filter(finding => aiExecutionError(finding)).length
  const parsingDiagnostics = review.findings.filter(finding => finding.rule_id === 'PARSING_READY').length
  const modelStatus = review.decision_model.status
  const modelStatusText: Record<string, string> = {
    not_run: '此版本尚无AI审核结果',
    pending: '此版本尚无AI审核结果',
    unknown: '结果未知，待核实',
    failed: 'AI 请求失败，可重试',
    error: 'AI 请求失败，可重试',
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
  const items = review.findings.map((finding) => {
    const advisory = review.advisories[finding.finding_id]
    const hasReviewRefs = Boolean(finding.evidence_refs?.length)
    const evidence = reviewEvidenceRows(hasReviewRefs ? finding.evidence_refs : finding.evidence, current ? documents : [])
    return {
      key: finding.finding_id,
      label: <Space wrap>
        <Tag color={statusColor[finding.status]}>{aiExecutionError(finding) ? 'AI执行失败' : statusLabel[finding.status]}</Tag>
        {finding.rule_id === 'PARSING_READY' && <Tag>识别诊断</Tag>}
        <Typography.Text strong>{finding.rule_name}</Typography.Text>
        <Typography.Text code>{finding.rule_id}</Typography.Text>
        <Typography.Text type="secondary">{finding.dimension}</Typography.Text>
        {finding.business_conflict && <Tag color="warning">规则原文存在口径冲突</Tag>}
        {finding.resolution && <Tag>已留痕</Tag>}
      </Space>,
      children: <Space direction="vertical" size={8} style={{ width: '100%' }}>
        <Typography.Text type="secondary">规则标识：{finding.rule_id} · Finding：{finding.finding_id} · 来源层级：{finding.tier}</Typography.Text>
        <Typography.Paragraph style={{ margin: 0 }}>{finding.reason ?? finding.why}</Typography.Paragraph>
        {aiExecutionError(finding) && <Typography.Text type="secondary">AI执行失败：{aiExecutionError(finding)}；本项未形成有效AI初判，不代表材料已证实不通过。业务状态：{finding.status}</Typography.Text>}
        {finding.reminder && <Alert type="warning" showIcon message="人工提醒"
          description={Array.isArray(finding.reminder) ? finding.reminder.join('；') : finding.reminder} />}
        {typeof finding.confidence === 'number' && <Typography.Text type="secondary">初判置信度：{(finding.confidence * 100).toFixed(0)}%</Typography.Text>}
        {finding.route && <Typography.Text type="secondary">初判路径：{finding.route}</Typography.Text>}
        {finding.c1_review && <Typography.Text>C1 复核：{aiExecutionError(finding) ? 'AI执行失败' : statusLabel[finding.c1_review.status]}{(finding.c1_review.reason ?? finding.c1_review.why) && ` · ${finding.c1_review.reason ?? finding.c1_review.why}`}</Typography.Text>}
        {!!finding.hard_rule_difference && <Alert type="warning" showIcon message="硬规则与 AI 初判存在差异"
          description="保留本次初判状态及代码规则原始结果；终态操作仍需按权限完成留痕处置。" />}
        {finding.rule_result_before_c1 != null && <Collapse size="small" items={[{
          key: 'original-rule', label: '代码规则原始结果',
          children: <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify(finding.rule_result_before_c1, null, 2)}</pre>,
        }]} />}
        {finding.suggestion && <Typography.Text type="secondary">处理建议：{finding.suggestion}</Typography.Text>}
        {finding.completion_blocked_reason && <Alert type="warning" showIcon
          message={finding.completion_blocked_reason}
          description="请在材料中核实、更正或补充证据，然后重新运行审核。此项不能通过登记已处理解除。" />}
        {evidence.length === 0 && <Typography.Text type="secondary">本项未提供材料证据，无法定位。</Typography.Text>}
        {evidence.length > 0 && <div>
          <Typography.Text strong>{hasReviewRefs ? "AI 引用与证据说明" : "材料证据（原规则记录，不代表 AI 已核验）"}</Typography.Text>
          {evidence.map((line, index) => <Space key={index} wrap>
            <span>{line.text}</span>
            <Typography.Text type="secondary">{line.source?.doc_code ?? "来源未提供"} · {validReviewLocation(line.source) ? `第 ${line.source!.page} 页 · BBox ${line.source!.bbox!.join(", ")}` : "无法定位：缺少原件或有效页码/BBox"}</Typography.Text>
            {line.source?.pdf_file && <Button
              type="link"
              size="small"
              onClick={() => onLocate?.(line.source)}
            >{validReviewLocation(line.source) ? "定位原文" : "查看原件（无法定位）"}</Button>}
          </Space>)}
        </div>}
        {finding.candidate_reference && <Alert type="warning"
          message={`待核实的文字比对：${finding.candidate_reference.why}`}
          description={<Space direction="vertical">
            <Typography.Text>{finding.candidate_reference.notice}</Typography.Text>
            {reviewEvidenceRows(finding.candidate_reference.evidence, current ? documents : []).map((line, index) => <Space key={index} wrap>
              <span>{line.text}</span>
              <Typography.Text type="secondary">{line.source?.doc_code ?? "来源未提供"} · {validReviewLocation(line.source) ? `第 ${line.source!.page} 页 · BBox ${line.source!.bbox!.join(", ")}` : "无法定位：缺少原件或有效页码/BBox"}</Typography.Text>
            {line.source?.pdf_file && <Button type="link" size="small" onClick={() => onLocate?.(line.source)}>{validReviewLocation(line.source) ? "查看比对原文" : "查看比对原件（无法定位）"}</Button>}
            </Space>)}
          </Space>} />}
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
        {canReview && current && ((finding.requires_resolution && !finding.resolution) || finding.business_conflict) && <Space direction="vertical" style={{ width: '100%' }}>
          <Input.TextArea
            aria-label={`向AI提问：${finding.rule_name}`}
            value={questions[finding.finding_id] ?? defaultQuestion}
            rows={2}
            maxLength={2000}
            placeholder="针对本项规则提问；AI意见会保留引用，不改变审核结论"
            onChange={(event) => setQuestions((value) => ({ ...value, [finding.finding_id]: event.target.value }))}
          />
          <Button icon={<QuestionCircleOutlined />} loading={acting} disabled={acting || !(questions[finding.finding_id] ?? defaultQuestion).trim()}
            onClick={() => void askAdvice(finding)}>请求 AI 参考</Button>
          <Space wrap>
          {finding.requires_resolution && !finding.resolution && !finding.completion_blocked_reason && <Button
            type={finding.status === 'fail' ? 'default' : 'primary'}
            danger={finding.status === 'fail'}
            icon={<CheckOutlined />}
            onClick={() => { setResolving(finding); setReason('') }}
          >{finding.status === 'fail' ? '登记人工例外' : '确认已核实'}</Button>}
          </Space>
        </Space>}
      </Space>,
    }
  })

  return <div>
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
      {canReview && (!current || ['pending', 'not_run', 'failed', 'error'].includes(modelStatus) || review.status === 'not_run') && <Button icon={<ReloadOutlined />} loading={acting} disabled={acting} onClick={() => void runReview()}>
        {['failed', 'error'].includes(modelStatus) ? '重试审核' : '开始初审'}
      </Button>}
      <Button loading={loading} disabled={acting} onClick={() => void load()}>刷新审核状态</Button>
    </Space>
    {modelStatus === 'pending' && <Alert
      type="info"
      showIcon
      style={{ marginBottom: 12 }}
      message="此版本尚无AI审核结果"
      description="当前未提供正在处理的状态。刷新仅查看已有结果；开始初审会处理字段并执行规则审核。"
    />}
    {(modelStatus === 'unknown' || modelStatus === 'failed' || modelStatus === 'error' || review.decision_model.reason) && review.status !== 'not_run' && modelStatus !== 'pending' && <Alert
      type={modelStatus === 'failed' || modelStatus === 'error' ? 'warning' : 'info'}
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
    {review.findings.length ? <Collapse items={items} /> : <Empty description="暂无业务审核项" />}
    {resolving && <Card size="small" title={resolving.status === 'fail' ? '登记人工例外' : '确认人工核实'} style={{ marginTop: 12 }}>
      <Typography.Paragraph>{resolving.rule_name}：{resolving.why}</Typography.Paragraph>
      <Input.TextArea value={reason} rows={3} maxLength={2000} placeholder="填写核实依据或例外审批理由" onChange={(event) => setReason(event.target.value)} />
      <Space style={{ marginTop: 8 }}>
        <Button type="primary" loading={acting} onClick={() => void submit()}>保存处置</Button>
        <Button onClick={() => setResolving(null)}>取消</Button>
      </Space>
    </Card>}
  </div>
}
