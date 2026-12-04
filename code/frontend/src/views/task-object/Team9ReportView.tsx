import { Button, Empty, Tag } from 'antd'
import { useState } from 'react'
import type { BusinessReviewRun, DocumentOut, FieldSource } from '@/types'
import { typeLabel } from '@/utils'
import { summaryDisplayText, type SummaryDocumentType } from './PaymentReviewSummary'
import { findingEvidenceRows, findingScopeLabel } from './reviewEvidence'
import { findingRisk, riskLabels } from './reviewRisk'
import { projectTeam9Report, type ReportStatus } from './team9ReportProjection'
import ReviewEvidenceTable from './ReviewEvidenceTable'
import './Team9ReportView.css'

type ReportSection = 'report' | 'rules' | 'mail' | 'actions'
const labels: Record<ReportStatus, string> = { issue: '发现问题', pending: '待核', incomplete: '检查未完成', complete: '检查已完成' }
export default function Team9ReportView({ review, documents, documentTypes, historyRuns = [], historyCompare = null, onCompareHistory = () => {}, section, onSectionChange, onFinding, onLocate, onReturnToFields, statusLabel }: {
  review: BusinessReviewRun | null; documents: DocumentOut[]; documentTypes: SummaryDocumentType[]; guarantee: boolean; historyRuns: {id:number;created_at:string;status:string;input_hash:string}[]; historyCompare: Awaited<ReturnType<typeof import('@/api').api.compareReviewHistory>> | null; onCompareHistory: (before:number,after:number)=>void
  section: ReportSection; onSectionChange: (section: ReportSection) => void
  onFinding: (ids: string[]) => void; onLocate: (source: FieldSource) => void; onReturnToFields: () => void; statusLabel: string
}) {
  const [selectedGroup, setSelectedGroup] = useState<string | null>(null)
  const [filter, setFilter] = useState<'all' | ReportStatus>('all')
  const result = projectTeam9Report(review, documents, typeLabel)
  const currentGroup = result.groups.find(group => group.key === selectedGroup) ?? result.groups[0]
  const rows = (currentGroup?.rows ?? []).filter(row => filter === 'all' || row.status === filter)
  const findings = review?.findings ?? []
  const display = (value: string) => summaryDisplayText(value, documentTypes, findings)
  return <div className="team9-report-layout">
    <aside className="team9-report-navigation" aria-label="本轮审核概览">
      <strong>本轮审核概览</strong>
      <p>审核版本 {review?.run_id != null ? `#${review.run_id}` : '暂无'}{review?.run_id != null && !review.is_current ? ' · 历史结果' : ''}</p>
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
        <div className="team9-report-heading"><h3>审核反馈 · {review?.run_id != null ? `第 ${review.run_id} 版` : '暂无版本'}</h3>
          <Button onClick={onReturnToFields}>返回信息核对</Button></div>
        <p className="team9-report-note">按现有审核项逐项展示，保留主体与真实结论；当前未提供 Team9 合并回复及独立跟进状态。</p>
        <div className="team9-report-filters" role="group" aria-label="筛选审核反馈">
          {([{ key: 'all', label: '全部' }, { key: 'issue', label: '发现问题' }, { key: 'pending', label: '待核' }, { key: 'incomplete', label: '检查未完成' }, { key: 'complete', label: '检查已完成' }] as const).map(option =>
            <Button key={option.key} size="small" type={filter === option.key ? 'primary' : 'default'} aria-pressed={filter === option.key} onClick={() => setFilter(option.key)}>{option.label}</Button>)}
        </div>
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
        <p>返回信息核对后，保存的修改会标记待更新；审核需由有权限人员显式触发。</p>
        <p>跨轮只比较已保存的状态、理由和风险；不含原件快照或变化原因。</p>
        <label>比较轮次 <select aria-label="较早审核轮次" onChange={event => { const before=Number(event.target.value); const after=review?.run_id; if(before && after && before!==after) onCompareHistory(before,after) }} defaultValue=""><option value="" disabled>选择较早版本</option>{historyRuns.filter(run=>run.id!==review?.run_id).map(run=><option key={run.id} value={run.id}>第 {run.id} 版 · {run.created_at}</option>)}</select></label>
        {historyCompare && <div><p>审核版本 {historyCompare.before_run_id} → {historyCompare.after_run_id}；无法可靠对齐 {historyCompare.unmatched_before + historyCompare.unmatched_after} 项。</p>{historyCompare.changes.map(change=><p key={`${change.finding_id}:${change.subject_id ?? ''}`}>{change.kind} · {change.rule_id} · {change.subject_id ?? '主体未明确'}{Object.entries(change.fields ?? {}).map(([key,value])=>` · ${key}: ${String(value.before ?? '无')} → ${String(value.after ?? '无')}`)}</p>)}</div>}
        <Button onClick={onReturnToFields}>返回信息核对</Button>{' '}
        <Button onClick={() => document.querySelector('.workbench-case-toolbar')?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })}>查看本轮操作</Button>
      </div>
    </div>
  </div>
}
