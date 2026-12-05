import { Button, Empty, Input, Select, Tag, message } from 'antd'
import { useEffect, useState } from 'react'
import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut, FieldSource } from '@/types'
import { typeLabel } from '@/utils'
import { summaryDisplayText, type SummaryDocumentType } from './PaymentReviewSummary'
import { findingEvidenceRows, findingScopeLabel } from './reviewEvidence'
import { findingRisk, riskLabels } from './reviewRisk'
import { projectTeam9Report, type ReportStatus } from './team9ReportProjection'
import ReviewEvidenceTable from './ReviewEvidenceTable'
import { reportOperationsApi, type ReportOperationRecord } from './reportOperationsApi'
import './Team9ReportView.css'

type ReportSection = 'report' | 'rules' | 'mail' | 'actions'
const labels: Record<ReportStatus, string> = { issue: '发现问题', pending: '待核', incomplete: '检查未完成', complete: '检查已完成' }
export default function Team9ReportView({ code, canWriteOperations, review, documents, documentTypes, historyRuns = [], historyCompare = null, onCompareHistory = () => {}, section, onSectionChange, onFinding, onLocate, onReturnToFields, statusLabel }: {
  code: string; canWriteOperations: boolean; review: BusinessReviewRun | null; documents: DocumentOut[]; documentTypes: SummaryDocumentType[]; guarantee: boolean; historyRuns: {id:number;created_at:string;status:string;input_hash:string}[]; historyCompare: Awaited<ReturnType<typeof import('@/api').api.compareReviewHistory>> | null; onCompareHistory: (before:number,after:number)=>void
  section: ReportSection; onSectionChange: (section: ReportSection) => void
  onFinding: (ids: string[]) => void; onLocate: (source: FieldSource) => void; onReturnToFields: () => void; statusLabel: string
}) {
  const [selectedGroup, setSelectedGroup] = useState<string | null>(null)
  const [filter, setFilter] = useState<'all' | ReportStatus>('all')
  const [operations, setOperations] = useState<ReportOperationRecord[]>([])
  const [operationsLoading, setOperationsLoading] = useState(false)
  const [operationsError, setOperationsError] = useState('')
  const [operationText, setOperationText] = useState('')
  const [followUpText, setFollowUpText] = useState('')
  const [followUp, setFollowUp] = useState<'unset' | 'yes' | 'no'>('unset')
  const [savingOperation, setSavingOperation] = useState(false)
  const [operationGroupKey, setOperationGroupKey] = useState<string | null>(null)
  const result = projectTeam9Report(review, documents, typeLabel)
  const currentGroup = result.groups.find(group => group.key === selectedGroup) ?? result.groups[0]
  const rows = (currentGroup?.rows ?? []).filter(row => filter === 'all' || row.status === filter)
  const findings = review?.findings ?? []
  const display = (value: string) => summaryDisplayText(value, documentTypes, findings)
  useEffect(() => {
    let active = true
    setOperations([]); setOperationsError('')
    if (!review?.run_id) { setOperationsLoading(false); return () => { active = false } }
    setOperationsLoading(true)
    void reportOperationsApi.get(code, review.run_id).then(result => { if (active) setOperations(result.records) })
      .catch(() => { if (active) setOperationsError('运营记录读取失败，请刷新本轮状态。') })
      .finally(() => { if (active) setOperationsLoading(false) })
    return () => { active = false }
  }, [code, review?.run_id])
  const operationGroups = [...new Map((currentGroup?.rows ?? []).map(({ finding }) => {
    const subject = finding.subject_id ?? finding.subject_scope?.id ?? null
    const payment = (finding as BusinessReviewFinding & { payment_id?: string | null }).payment_id ?? null
    const unassigned = currentGroup?.key === 'unassigned'
    const noObjectIdentity = subject == null && payment == null
    // A frozen material target is a safe grouping boundary even when the
    // source data does not identify a subject/payment. Keep those findings in
    // one explicitly unresolved material group; unknown-target rows stay
    // separate and read-only below.
    const key = unassigned ? `unassigned:${finding.finding_id}` : noObjectIdentity ? 'object-unresolved' : `${subject ?? ''}|${payment ?? ''}`
    const subjectLabel = finding.subject_label || finding.subject_scope?.name || finding.subject_scope?.label
    const paymentLabel = (finding as BusinessReviewFinding & { payment_label?: string | null }).payment_label
    return [key, { key, subject, payment, label: unassigned ? '材料目标未明确' : noObjectIdentity
        ? `${currentGroup?.label || '本组材料'} · 对象未明确` : [currentGroup?.label,
        subjectLabel, paymentLabel].filter(Boolean).join(' · ') || '本组材料',
      canRecord: !unassigned,
      findingIds: unassigned ? [finding.finding_id] : noObjectIdentity ? currentGroup?.rows.filter(row => (row.finding.subject_id ?? row.finding.subject_scope?.id ?? null) == null
        && ((row.finding as BusinessReviewFinding & { payment_id?: string | null }).payment_id ?? null) == null).map(row => row.finding.finding_id) ?? [] : currentGroup?.rows.filter(row => (row.finding.subject_id ?? row.finding.subject_scope?.id ?? null) === subject
        && ((row.finding as BusinessReviewFinding & { payment_id?: string | null }).payment_id ?? null) === payment).map(row => row.finding.finding_id) ?? [] }]
  })).values()]
  const operationGroup = operationGroups.find(group => group.key === operationGroupKey) ?? null
  const currentOperation = operationGroup
    ? operations.filter(row => row.scope.finding_ids.length === operationGroup.findingIds.length
      && operationGroup.findingIds.every(id => row.scope.finding_ids.includes(id))).sort((a, b) => a.event_id - b.event_id).at(-1) ?? null
    : null
  const openOperation = (group: typeof operationGroups[number]) => {
    setOperationGroupKey(group.key)
    const saved = operations.filter(row => row.scope.finding_ids.length === group.findingIds.length
      && group.findingIds.every(id => row.scope.finding_ids.includes(id))).sort((a, b) => a.event_id - b.event_id).at(-1)
    setOperationText(saved?.response_text ?? '')
    setFollowUp(saved?.needs_follow_up == null ? 'unset' : saved.needs_follow_up ? 'yes' : 'no')
    setFollowUpText(saved?.follow_up_text ?? '')
    onSectionChange('actions')
  }
  const saveOperation = async () => {
    if (!review?.run_id || !review.input_hash || !operationGroup) return
    setSavingOperation(true)
    try {
      const result = await reportOperationsApi.save(code, {
        expected_run_id: review.run_id, expected_input_hash: review.input_hash,
        expected_event_id: currentOperation?.event_id ?? null,
        finding_ids: operationGroup.findingIds, subject_id: operationGroup.subject,
        payment_id: operationGroup.payment,
        response_text: operationText, needs_follow_up: followUp === 'unset' ? null : followUp === 'yes', follow_up_text: followUpText,
      })
      setOperations(result.records); message.success('运营回复与跟进已保存')
    } catch (error) { message.error(error instanceof Error ? error.message : '运营记录保存失败，请刷新后重试。') }
    finally { setSavingOperation(false) }
  }
  return <div className="team9-report-layout">
    <aside className="team9-report-navigation" aria-label="本轮审核概览">
      <strong>本轮审核概览</strong>
      <p>{review?.created_at ? `本轮结果 · ${review.created_at}` : '暂无已保存结果'}{review?.run_id != null && !review.is_current ? ' · 历史结果' : ''}</p>
      <dl className="team9-report-counts"><div><dt>发现问题</dt><dd>{result.counts.issue}</dd></div><div><dt>待核（含未明确人工原因）</dt><dd>{result.counts.pending}</dd></div><div><dt>检查未完成</dt><dd>{result.counts.incomplete}</dd></div><div><dt>检查已完成</dt><dd>{result.counts.complete}</dd></div></dl>
      <p>{result.note}</p><strong>规则目标材料</strong><p>仅按已核对的本次规则版本显示目标材料；未明确的项目单独列出。</p>
      <nav aria-label="材料类型">{result.groups.map(group => <button type="button" key={group.key}
        className={currentGroup?.key === group.key ? 'active' : ''} aria-current={currentGroup?.key === group.key ? 'true' : undefined}
        onClick={() => setSelectedGroup(group.key)}>{group.label} <span>{group.rows.length}</span></button>)}</nav>
    </aside>
    <div className="team9-report-main">
      <div className="team9-report-tabs" role="group" aria-label="报告内容">
        {([{ key: 'report', label: '本轮审核反馈' }, { key: 'rules', label: '规则与证据' }, { key: 'mail', label: '审核邮件' }, { key: 'actions', label: '本轮操作' }] as const).map(item =>
          <Button key={item.key} type={section === item.key ? 'primary' : 'default'} aria-pressed={section === item.key}
            onClick={() => onSectionChange(item.key)}>{item.label}</Button>)}
      </div>
      <div hidden={section !== 'report'}>
        <div className="team9-report-heading"><h3>本轮审核反馈{review?.created_at ? ` · ${review.created_at}` : ''}</h3>
          <Button onClick={onReturnToFields}>返回信息核对</Button></div>
        <p className="team9-report-note">按现有审核项逐项展示，运营回复与独立跟进只显示人工明确记录，不由风险或处置状态推导。</p>
        <div className="team9-report-filters" role="group" aria-label="筛选审核反馈">
          {([{ key: 'all', label: '全部' }, { key: 'issue', label: '发现问题' }, { key: 'pending', label: '待核' }, { key: 'incomplete', label: '检查未完成' }, { key: 'complete', label: '检查已完成' }] as const).map(option =>
            <Button key={option.key} size="small" type={filter === option.key ? 'primary' : 'default'} aria-pressed={filter === option.key} onClick={() => setFilter(option.key)}>{option.label}</Button>)}
        </div>
        {operationGroups.length > 0 && <div className="team9-report-operation-groups" aria-label="材料对象运营记录">
          <strong>本组运营回复与跟进</strong>
          <p className="team9-report-note">按材料对象及主体／支付对象一次记录，底层审核项仍保留逐项查看。</p>
          {operationGroups.map(group => {
            const saved = operations.filter(row => row.scope.finding_ids.length === group.findingIds.length
              && group.findingIds.every(id => row.scope.finding_ids.includes(id))).sort((a, b) => a.event_id - b.event_id).at(-1)
            return <div key={group.key} className="team9-report-operation-group">
              <span>{group.label} · {group.findingIds.length} 项</span>
              <span className="team9-report-note">{saved ? `已记录${saved.needs_follow_up === null ? '' : saved.needs_follow_up ? '，需跟进' : '，无需跟进'}` : '未记录'}</span>
              {saved?.response_text && <p>运营回复：{saved.response_text}</p>}
              {saved?.needs_follow_up != null && <p>独立跟进：{saved.needs_follow_up ? '需要跟进' : '无需跟进'}{saved.follow_up_text ? ` · ${saved.follow_up_text}` : ''}</p>}
              {canWriteOperations && group.canRecord && <Button type="link" size="small" disabled={operationsLoading || !!operationsError} onClick={() => openOperation(group)}>记录本组</Button>}
              {!group.canRecord && <span className="team9-report-note">目标未明确，仅供查看</span>}
            </div>
          })}
        </div>}
        {!result.available ? <Empty description="本轮尚无已保存的审核结果" /> : !rows.length ? <Empty description="当前材料类别没有符合筛选条件的审核项" /> : <div className="team9-report-table-wrap"><table className="team9-report-table">
          <thead><tr><th>材料类型</th><th>本轮审核反馈</th><th>检查与处置</th></tr></thead>
          <tbody>{rows.map(({ finding, status }) => <tr key={finding.finding_id}>
            <td>{currentGroup?.label}{findingScopeLabel(finding) && <div>{findingScopeLabel(finding)}</div>}</td>
            <td><strong>{display(finding.rule_name)}</strong>：{display(finding.reason || finding.why || '本项未提供判断说明')}
              <div><Button type="link" size="small" onClick={() => onFinding([finding.finding_id])}>查看规则与依据</Button></div></td>
            <td><span>{labels[status]}</span><div>{finding.resolution ? `已记录处置${finding.resolution_review_required ? '，待复核' : ''}` : '未记录处置'}</div></td>
          </tr>)}</tbody>
        </table></div>}
      </div>
      <div hidden={section !== 'rules'}>
        <h3>{currentGroup ? `${currentGroup.label} · 规则与证据` : '规则与证据'}</h3>
        {!currentGroup?.rows.length ? <Empty description="当前材料类别暂无审核项" /> : currentGroup.rows.map(({ finding }) => {
          const risk = review?.is_current ? findingRisk(finding) : null
          const evidence = findingEvidenceRows(finding, review?.is_current && review.run_id != null ? documents : [])
          return <details className="team9-report-rule" key={finding.finding_id}>
            <summary>{findingScopeLabel(finding) ? `${findingScopeLabel(finding)} · ` : ''}{finding.rule_name} {risk && <Tag className={`rule-risk-tag risk-${risk}`}>{riskLabels[risk]}</Tag>}</summary>
            <p>{finding.reason || finding.why || '本项未提供判断说明'}</p>
            {finding.rule_revision ? <p>本次规则：{finding.rule_revision.rule_id} · 版本 {finding.rule_revision.version} · {finding.rule_revision.description}</p> : <p>本项未保存规则正文。</p>}
            {evidence.length ? <ReviewEvidenceTable rows={evidence} onLocate={onLocate} /> : <p>本项未提供可定位的字段依据。</p>}
            <Button type="link" size="small" onClick={() => onFinding([finding.finding_id])}>查看完整分析与处置</Button>
          </details>
        })}
      </div>
      <div hidden={section !== 'actions'}><h3>本轮操作</h3><p>当前任务状态：{statusLabel}</p>
        {operationsError && <p role="alert" className="team9-report-note">{operationsError}</p>}
        {operationGroup && <div className="team9-report-operation">
          <p>记录对象：{operationGroup.label} · {operationGroup.findingIds.length} 项审核结果</p>
          <Input.TextArea value={operationText} onChange={event => setOperationText(event.target.value)} rows={3} maxLength={20000} placeholder="人工运营回复（可空，不改变审核结论）" disabled={!canWriteOperations || savingOperation} />
          <Select value={followUp} onChange={value => setFollowUp(value)} disabled={!canWriteOperations || savingOperation} options={[{value:'unset',label:'跟进状态：未记录'},{value:'yes',label:'需要跟进'},{value:'no',label:'无需跟进'}]} style={{marginTop:8,minWidth:180}} />
          <Input.TextArea value={followUpText} onChange={event => setFollowUpText(event.target.value)} rows={2} maxLength={20000} placeholder="独立跟进说明（可空）" disabled={!canWriteOperations || savingOperation} style={{marginTop:8}} />
          {canWriteOperations ? <Button type="primary" loading={savingOperation} onClick={() => void saveOperation()} style={{marginTop:8}}>保存本轮运营记录</Button> : <p>当前角色只读；经办人可保存人工记录。</p>}
          {currentOperation && <p className="team9-report-note">经办人记录 · {currentOperation.created_at} · {currentOperation.response_text || '未填写运营回复'} · {currentOperation.needs_follow_up === null ? '跟进未记录' : currentOperation.needs_follow_up ? '需要跟进' : '无需跟进'}</p>}
        </div>}
        {!operationGroup && <p>从本轮审核反馈的材料对象组选择“记录本组”，一次记录该组真实审核结果。</p>}
        <p>返回信息核对后，保存的修改会标记待更新；审核需由有权限人员显式触发。</p>
        <p>跨轮只比较已保存的状态、理由和风险；不含原件快照或变化原因。</p>
        <label>比较历史时间 <select aria-label="较早审核时间" onChange={event => { const before=Number(event.target.value); const after=review?.run_id; if(before && after && before!==after) onCompareHistory(before,after) }} defaultValue=""><option value="" disabled>选择较早时间</option>{historyRuns.filter(run=>run.id!==review?.run_id).map(run=><option key={run.id} value={run.id}>{run.created_at}</option>)}</select></label>
        {historyCompare && <div><p>审核版本 {historyCompare.before_run_id} → {historyCompare.after_run_id}；无法可靠对齐 {historyCompare.unmatched_before + historyCompare.unmatched_after} 项。</p>{historyCompare.changes.map(change=><p key={`${change.finding_id}:${change.subject_id ?? ''}`}>{change.kind} · {change.rule_id} · {change.subject_id ?? '主体未明确'}{Object.entries(change.fields ?? {}).map(([key,value])=>` · ${key}: ${String(value.before ?? '无')} → ${String(value.after ?? '无')}`)}</p>)}</div>}
        <Button onClick={onReturnToFields}>返回信息核对</Button>{' '}
        <Button onClick={() => document.querySelector('.workbench-case-toolbar')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })}>查看本轮操作</Button>
      </div>
    </div>
  </div>
}
