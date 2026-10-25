import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Empty, Form, Input, InputNumber, Modal, Select, Space, Table, Tag } from 'antd'
import { businessReviewApi as api } from '@/business-review/api'
import type { BusinessReview, ReviewEvidence, ReviewFinding } from './types'
import RiskDiscussion from './RiskDiscussion'
import ReviewHistory from './ReviewHistory'
import GoodsReviewDialog from './GoodsReviewDialog'

const labels = { pass: '通过', fail: '存在差异', pending: '待处理', not_applicable: '不适用' }
const colors = { pass: 'green', fail: 'red', pending: 'orange', not_applicable: 'default' }
const lanes = { rule: '字段强校验', decision: '决策模型', llm: '语言模型', human: '人工处置' }
const display = (value: unknown) => typeof value === 'string' ? value : JSON.stringify(value)
const evidenceValue = (evidence: ReviewEvidence) => {
  if (evidence.field !== 'trade_terms_scope') return display(evidence.value)
  if (!evidence.value || typeof evidence.value !== 'object') return '尚未核读完整条款'
  const scope = evidence.value as Record<string, unknown>
  const references: Record<string, string> = { none: '无引用条款', included: '引用条款已包含', missing: '引用条款缺失' }
  return `${scope.all_pages_checked === true ? '已逐页核读' : '未完成逐页核读'}；${references[String(scope.references)] ?? '引用范围待确认'}；${String(scope.clauses ?? '')}`
}
const evidenceLabel = (evidence: ReviewEvidence) => {
  if (evidence.field === 'payment_terms') return '支付条款'
  if (evidence.field === 'payment_terms_absence_checked') return '支付条款未约定核读记录'
  if (evidence.field === 'trade_terms_scope') return '整份条款核读记录'
  const row = /^_records\.(\w+)\[(\d+)\]\.(\w+)(?::\d+)?$/.exec(evidence.field)
  if (!row) return evidence.field
  const lists: Record<string, string> = { borrowers: '借款人清单', borrower_allocations: '主体授信分配', facility_limits: '授信组额度', facility_terms: '授信条款', line_items: '货物明细' }
  const cells: Record<string, string> = { name: '法定名称', short_name: '登记简称', name_local: '中文名称', borrower_name: '借款人', facility_name: '授信品种', amount: '金额', currency: '币种', clause_heading: '条款标题', clause_text: '完整条款', description: '商品说明', quantity: '数量', unit: '计量单位', line_no: '原件行号', unit_price: '单价' }
  return `${lists[row[1]] ?? row[1]}第 ${Number(row[2]) + 1} 行 · ${cells[row[3]] ?? row[3]}`
}

interface Props {
  code: string
  canReview: boolean
  readOnly?: boolean
  materialVersion?: string
  onReady: (ready: boolean) => void
  onChanged: () => void
  onSource: (evidence: ReviewEvidence) => void
}

export default function BusinessReviewPanel({ code, canReview, readOnly = false, materialVersion, onReady, onChanged, onSource }: Props) {
  const { message } = App.useApp()
  const [review, setReview] = useState<BusinessReview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [filter, setFilter] = useState('all')
  const [target, setTarget] = useState<ReviewFinding | null>(null)
  const [editing, setEditing] = useState<ReviewEvidence | null>(null)
  const [scopeEvidence, setScopeEvidence] = useState<ReviewEvidence | null>(null)
  const [discussion, setDiscussion] = useState<ReviewFinding | null>(null)
  const [retrying, setRetrying] = useState(false)
  const [recovering, setRecovering] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [goodsOpen, setGoodsOpen] = useState(false)
  const [dispositionForm] = Form.useForm()
  const [correctionForm] = Form.useForm()
  const [retryForm] = Form.useForm()
  const [recoveryForm] = Form.useForm()
  const [scopeForm] = Form.useForm()
  const requestVersion = useRef(0)
  const readyRef = useRef(onReady)
  readyRef.current = onReady
  const apply = useCallback((data: BusinessReview) => {
    setReview(data)
    readyRef.current(!readOnly && !data.stale && data.status === 'completed' && !!data.report?.ready_to_complete)
  }, [readOnly])

  useEffect(() => {
    const version = ++requestVersion.current
    setReview(null); setBusy(false); setError(''); setTarget(null); setEditing(null); setScopeEvidence(null); setDiscussion(null); setRetrying(false); setRecovering(false); setHistoryOpen(false); setGoodsOpen(false); readyRef.current(false)
    api.businessReview(code).then((data) => { if (version === requestVersion.current) apply(data) })
      .catch(() => { if (version === requestVersion.current) setError('未能读取业务审核，请重试') })
    return () => { requestVersion.current++ }
  }, [code, materialVersion, refreshKey, apply])

  const run = async () => {
    const version = requestVersion.current
    setBusy(true); setError(''); readyRef.current(false)
    try { const data = await api.runBusinessReview(code); if (version === requestVersion.current) { apply(data); onChanged() } }
    catch { if (version === requestVersion.current) setError('审核未完成。已有差异不会因此变为通过，请检查服务后重试。') }
    finally { if (version === requestVersion.current) setBusy(false) }
  }
  const report = review?.report
  const locked = busy || readOnly || review?.status === 'running'
  const findings = report?.findings ?? []
  const options = Array.from(new Map((target?.evidence ?? []).map((e) => [e.ref, { value: e.ref, label: `${e.doc_code} · ${e.field}` }])).values())

  const submitRetry = async () => {
    if (!report || !review?.revision) return
    const values = await retryForm.validateFields().catch(() => null)
    if (!values) return
    const version = requestVersion.current
    setBusy(true); setError(''); readyRef.current(false)
    try {
      const data = await api.retryBusinessReview(code, { ...values, input_digest: report.input_digest, revision: review.revision })
      if (version === requestVersion.current) { apply(data); setRetrying(false); onChanged(); message.success('未决项重试完成，原报告已保留') }
    } catch {
      if (version === requestVersion.current) {
        setError('未决项重试未完成，原报告已保留，请刷新确认当前版本。')
        try { const data = await api.businessReview(code); if (version === requestVersion.current) apply(data) } catch { /* Retain the displayed report until refresh succeeds. */ }
      }
    } finally { if (version === requestVersion.current) setBusy(false) }
  }

  const submitRecovery = async () => {
    if (!review?.input_digest || !review.revision) return
    const values = await recoveryForm.validateFields().catch(() => null)
    if (!values) return
    const version = requestVersion.current
    setBusy(true); setError(''); readyRef.current(false)
    try {
      const data = await api.recoverBusinessReview(code, { ...values, input_digest: review.input_digest, revision: review.revision })
      if (version === requestVersion.current) { apply(data); setRecovering(false); onChanged(); message.success('本轮审核已完成，请复核当前结论') }
    } catch {
      if (version === requestVersion.current) {
        setError('未能接管本轮审核。原审核可能仍在执行，或材料、实现版本已变化；请刷新并查看提示。')
        try { const data = await api.businessReview(code); if (version === requestVersion.current) apply(data) } catch { /* Keep the current display read-only. */ }
      }
    } finally { if (version === requestVersion.current) setBusy(false) }
  }

  const submitDisposition = async () => {
    if (!target || !report || !review?.revision) return
    const values = await dispositionForm.validateFields().catch(() => null)
    if (!values) return
    const version = requestVersion.current
    setBusy(true)
    try {
      const data = await api.disposeBusinessReview(code, { ...values, input_digest: report.input_digest, revision: review.revision, finding_id: target.id })
      if (version === requestVersion.current) { apply(data); setTarget(null); message.success('人工处置已记录，原判保留') }
    } catch { if (version === requestVersion.current) setError('人工处置未保存，请检查理由、依据及当前材料版本后重试。') }
    finally { if (version === requestVersion.current) setBusy(false) }
  }
  const submitCorrection = async () => {
    if (!editing || !report) return
    const values = await correctionForm.validateFields().catch(() => null)
    if (!values) return
    let value: unknown
    // Missing OCR values still need a correction path. Keep entered decimals as
    // strings; the backend rule checks type/format after the reviewer cites the PDF.
    if (editing.value == null || typeof editing.value === 'string') value = values.value
    else if (typeof editing.value === 'number') {
      const literal = String(values.value).trim()
      // Check the literal format without converting or rounding entered digits.
      // Positivity and business meaning remain subject to the backend rules.
      if (!/^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(literal)) { message.error('请填写原件中的有效数字'); return }
      value = literal
    } else if (typeof editing.value === 'boolean') value = values.value === 'yes'
    else if (Array.isArray(editing.value)) value = String(values.value).split('\n').map((s) => s.trim()).filter(Boolean)
    else { message.error('请先确认此字段的数据类型后再更正'); return }
    const version = requestVersion.current
    setBusy(true)
    try {
      await api.correctBusinessField(code, { ...values, value, input_digest: report.input_digest, doc_code: editing.doc_code, field: editing.field })
      const data = await api.businessReview(code)
      if (version === requestVersion.current) {
        readyRef.current(false); setEditing(null); apply(data); onChanged(); message.success('更正已留痕，请重新审核当前材料')
      }
    } catch { if (version === requestVersion.current) setError('更正未保存，请检查原件、材料版本后重试；填写内容已保留。') }
    finally { if (version === requestVersion.current) setBusy(false) }
  }

  const submitScope = async () => {
    if (!scopeEvidence || !report) return
    const values = await scopeForm.validateFields().catch(() => null)
    if (!values) return
    const version = requestVersion.current
    setBusy(true)
    try {
      await api.reviewTradeTermsScope(code, { ...values, input_digest: report.input_digest, doc_code: scopeEvidence.doc_code })
      const data = await api.businessReview(code)
      if (version === requestVersion.current) { readyRef.current(false); apply(data); setScopeEvidence(null); onChanged(); message.success('条款核读已留痕，请重新审核当前材料') }
    } catch { if (version === requestVersion.current) setError('核读记录未保存，请核对原件页码与材料版本后重试。') }
    finally { if (version === requestVersion.current) setBusy(false) }
  }

  return <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Alert type={review?.stale ? 'warning' : 'info'} showIcon message={review?.stale ? '材料已变化，下方为旧版结果，请重新审核' : '字段强校验 → 决策模型 → 语言模型；未知和未核验事项会保留为待处理'}
      description="模型只处理尚未定论的语义项；确定性差异需纠正或补证。最终完成仍由审核人员确认。" />
    {error && <Alert type="error" message={error} showIcon />}
    {review?.error && <Alert type="error" message={review.error} showIcon />}
    {readOnly && <Alert type="info" showIcon message="任务已归档，审核报告和历史记录仅供查阅。" />}
    {review?.status === 'running' && report && <Alert type="warning" showIcon message="新一轮审核正在运行，下方为上轮报告，仅供查阅；请稍后刷新结论。" />}
    <Space wrap>
      {canReview && <Button type="primary" loading={busy} disabled={readOnly || review?.status === 'running'} onClick={() => void run()}>审核当前材料</Button>}
      {canReview && <Button disabled={locked || !!review?.stale || review?.status !== 'completed' || !report?.counts.pending}
        onClick={() => { retryForm.resetFields(); setRetrying(true) }}>重试待处理项</Button>}
      {canReview && review?.status === 'running' && <Button disabled={busy || readOnly || !!review.stale}
        onClick={() => { recoveryForm.resetFields(); recoveryForm.setFieldsValue({ mode: 'resume' }); setRecovering(true) }}>检查并恢复审核</Button>}
      {canReview && <Button disabled={busy} onClick={() => setHistoryOpen(true)}>查看历史报告</Button>}
      {canReview && <Button disabled={locked || !!review?.stale || !report} onClick={() => setGoodsOpen(true)}>核读货物表</Button>}
      <Button disabled={busy} onClick={() => setRefreshKey((key) => key + 1)}>刷新结论</Button>
      <Select aria-label="审核结果筛选" value={filter} onChange={setFilter} style={{ width: 160 }} options={[{ value: 'all', label: '全部结论' }, ...Object.entries(labels).map(([value, label]) => ({ value, label }))]} />
      {report && Object.entries(report.counts).map(([key, count]) => <Tag key={key}>{labels[key as keyof typeof labels]} {count}</Tag>)}
    </Space>
    {report ? <>
      <Descriptions size="small" column={2} items={[{ key: 'date', label: '业务日期', children: report.business_date }, { key: 'version', label: '规则版本', children: report.ruleset }]} />
      <Table<ReviewFinding> rowKey="id" size="small" pagination={{ pageSize: 10 }} scroll={{ x: 860 }} dataSource={findings.filter((f) => filter === 'all' || f.status === filter)} columns={[
        { title: '比对项', dataIndex: 'name', width: 180, render: (_, f) => <>{f.name}<br /><small>{f.rule_source}</small></> },
        { title: '结论', width: 110, render: (_, f) => <Tag color={colors[f.status]}>{labels[f.status]}</Tag> },
        { title: '依据与缺口', dataIndex: 'reason', render: (_, f) => <>{f.reason}{f.notes.map((note, i) => <div key={i} style={{ color: '#666' }}>{note}</div>)}</> },
        { title: '判定来源', width: 110, render: (_, f) => <>{lanes[f.lane]}{f.probability !== null && <div>{(f.probability * 100).toFixed(2)}%</div>}</> },
        { title: '处置', width: 120, render: (_, f) => canReview && f.status !== 'pass' && <Space direction="vertical">
          <Button size="small" disabled={locked || !!review?.stale} onClick={() => setDiscussion(f)}>与 AI 讨论</Button>
          <Button size="small" disabled={locked || review?.status !== 'completed' || !!review?.stale || (f.status === 'fail' && f.lane === 'rule')} onClick={() => { dispositionForm.resetFields(); setTarget(f) }}>人工复核</Button>
        </Space> },
      ]} expandable={{ expandedRowRender: (finding) => <Space direction="vertical" style={{ width: '100%' }}>
        {finding.evidence.length ? finding.evidence.map((e) => <Space key={e.ref} wrap>
          <span>{e.doc_code} · {evidenceLabel(e)}：{evidenceValue(e)}（第 {e.page} 页）</span>
          <Button size="small" disabled={!e.file} onClick={() => onSource(e)}>查看原件</Button>
          {canReview && e.field === 'trade_terms_scope' && <Button size="small" disabled={locked || !!review?.stale || !e.file} onClick={() => { setScopeEvidence(e); scopeForm.resetFields(); scopeForm.setFieldsValue({ all_pages_checked: false, references: 'missing', page: e.page }) }}>核读完整条款</Button>}
          {canReview && e.field !== 'trade_terms_scope' && !e.field.startsWith('_') && <Button size="small" disabled={locked || !!review?.stale} onClick={() => { setEditing(e); correctionForm.setFieldsValue({ value: e.value == null ? '' : typeof e.value === 'boolean' ? (e.value ? 'yes' : 'no') : Array.isArray(e.value) ? e.value.join('\n') : display(e.value), page: e.page, quote: e.quote, reason: '' }) }}>纠正并留痕</Button>}
          {canReview && ((finding.rule_id === 'T13' && e.field === 'contract_no') || (finding.id === 'T04' && e.field === 'payment_terms')) && <Button size="small" disabled={locked || !!review?.stale || !e.file}
            onClick={() => {
              setEditing({ ...e, ref: `${e.doc_code}.payment_terms_absence_checked`, field: 'payment_terms_absence_checked', value: false, quote: '' })
              correctionForm.setFieldsValue({ value: 'no', page: e.page, quote: '', reason: '' })
            }}>核读是否未约定支付条款</Button>}
        </Space>) : '此项尚缺足够字段或外部依据。'}
      </Space> }} />
    </> : <Empty description={review?.status === 'running' ? '审核正在运行，稍后刷新查看' : '当前材料尚无业务审核结果'} />}
    {discussion && report && <RiskDiscussion key={`${code}:${report.input_digest}:${review?.revision}:${discussion.id}`}
      code={code} digest={report.input_digest} finding={discussion} onClose={() => setDiscussion(null)} />}
    {historyOpen && <ReviewHistory key={`${code}:${review?.revision}`} code={code} onClose={() => setHistoryOpen(false)} />}
    {goodsOpen && canReview && !readOnly && report && <GoodsReviewDialog key={`${code}:${report.input_digest}`} code={code}
      inputDigest={report.input_digest} onClose={() => setGoodsOpen(false)} onSource={onSource} onSaved={async () => {
        const version = requestVersion.current
        const data = await api.businessReview(code)
        if (version === requestVersion.current) { readyRef.current(false); setGoodsOpen(false); apply(data); onChanged(); message.success('整表核读已留痕，请重新审核当前材料') }
      }} />}
    <Modal open={!!scopeEvidence} title={`核读完整条款 · ${scopeEvidence?.doc_code ?? ''}`} onCancel={() => setScopeEvidence(null)} onOk={() => void submitScope()} confirmLoading={busy} destroyOnHidden>
      <Alert showIcon type="info" message="请核查整份原件及其引用的背面、附件和通用条款。引用材料缺失时应先补件；已齐备的引用条款须包含在本份完整原件中。局部字段识别成功不能代替整份核读。" />
      {scopeEvidence && <Button onClick={() => onSource(scopeEvidence)}>查看原件</Button>}
      <Form form={scopeForm} layout="vertical">
        <Form.Item name="all_pages_checked" label="是否已核读全部页面" rules={[{ required: true }]}><Select options={[{ value: false, label: '尚未核读完毕' }, { value: true, label: '已逐页核读' }]} /></Form.Item>
        <Form.Item name="references" label="背面及引用条款" rules={[{ required: true }]}><Select options={[{ value: 'missing', label: '引用材料缺失，须先补件' }, { value: 'none', label: '原件没有引用其他条款' }, { value: 'included', label: '引用条款均已包含在本份原件并核读' }]} /></Form.Item>
        <Form.Item name="clauses" label="完整相关条款及页码（支付、定价、收款等）" rules={[{ required: true, whitespace: true, max: 3000 }]}><Input.TextArea rows={6} maxLength={3000} /></Form.Item>
        <Form.Item name="page" label="核读依据页码" rules={[{ required: true }]}><InputNumber min={1} /></Form.Item>
        <Form.Item name="quote" label="原件对应文字" rules={[{ required: true, whitespace: true }]}><Input.TextArea /></Form.Item>
        <Form.Item name="reason" label="核读范围及理由（至少10字）" rules={[{ required: true, whitespace: true, min: 10 }]}><Input.TextArea /></Form.Item>
      </Form>
    </Modal>
    <Modal open={retrying} title="重试当前材料的待处理项" onCancel={() => setRetrying(false)} onOk={() => void submitRetry()} confirmLoading={busy} destroyOnHidden>
      <Alert showIcon type="info" message="已确认结论会保留，旧报告可追溯。服务或证据未变化时，结果可能仍待处理。" />
      <Form form={retryForm} layout="vertical">
        <Form.Item name="reason" label="重试原因（至少10字）" rules={[{ required: true, whitespace: true, min: 10 }]}><Input.TextArea rows={3} /></Form.Item>
      </Form>
    </Modal>
    <Modal open={recovering} title="检查并恢复当前审核" onCancel={() => setRecovering(false)} onOk={() => void submitRecovery()} confirmLoading={busy} destroyOnHidden>
      <Alert showIcon type="info" message="系统会先确认原审核已停止。继续审核保留已完成步骤；从头重审会生成新修订，重新检查全部事项，旧报告保留供追溯。" />
      <Form form={recoveryForm} layout="vertical">
        <Form.Item name="mode" label="处理方式" rules={[{ required: true }]}><Select options={[{ value: 'resume', label: '继续尚未完成的审核' }, { value: 'restart', label: '从头重审全部事项' }]} /></Form.Item>
        <Form.Item name="reason" label="恢复原因（至少10字）" rules={[{ required: true, whitespace: true, min: 10 }]}><Input.TextArea rows={3} /></Form.Item>
      </Form>
    </Modal>
    <Modal open={!!target} title={`人工复核 · ${target?.name ?? ''}`} onCancel={() => setTarget(null)} onOk={() => void submitDisposition()} confirmLoading={busy} destroyOnHidden>
      <Form form={dispositionForm} layout="vertical">
        <Alert type="info" message="仅可引用本项依据；缺事实或外部核验时，请先补证并重新审核。" />
        <Form.Item name="decision" label="处置结论" rules={[{ required: true }]}><Select options={[{ value: 'pass', label: '人工确认通过', disabled: target?.route === 'facts' || target?.route === 'external' }, { value: 'fail', label: '保留异常' }, { value: 'not_applicable', label: '确认不适用', disabled: target?.route === 'facts' || target?.route === 'external' }]} /></Form.Item>
        <Form.Item name="evidence_refs" label="当前版本依据" rules={[{ required: true }]}><Select mode="multiple" options={options} /></Form.Item>
        <Form.Item name="reason" label="复核理由（至少10字）" rules={[{ required: true, whitespace: true, min: 10 }]}><Input.TextArea rows={4} /></Form.Item>
      </Form>
    </Modal>
    <Modal open={!!editing} title={`核对原件并更正 · ${editing ? evidenceLabel(editing) : ''}`} onCancel={() => setEditing(null)} onOk={() => void submitCorrection()} confirmLoading={busy} destroyOnHidden>
      <Form form={correctionForm} layout="vertical">
        {editing?.field === 'payment_terms_absence_checked' && <Alert showIcon type="info" message="请核读整份合同、订单或发票，记录核查范围和页码。没有提取到条款不代表原件未约定；保存后仍须重新审核。" />}
        <Form.Item name="value" label={editing?.field === 'payment_terms_absence_checked' ? '是否已核读并确认未约定支付条款' : Array.isArray(editing?.value) ? '正确内容（每行一项）' : '原件中的正确内容'} rules={[{ required: true }]}>
          {typeof editing?.value === 'boolean' ? <Select options={editing.field === 'payment_terms_absence_checked' ? [{ value: 'yes', label: '已核读，原件未约定' }, { value: 'no', label: '尚未确认未约定' }] : [{ value: 'yes', label: '是' }, { value: 'no', label: '否' }]} /> : <Input.TextArea />}
        </Form.Item>
        <Form.Item name="page" label="原件页码" rules={[{ required: true }]}><InputNumber min={1} /></Form.Item>
        <Form.Item name="quote" label="原件对应文字" rules={[{ required: true, whitespace: true }]}><Input.TextArea /></Form.Item>
        <Form.Item name="reason" label="更正原因（至少10字）" rules={[{ required: true, whitespace: true, min: 10 }]}><Input.TextArea /></Form.Item>
      </Form>
    </Modal>
  </Space>
}
