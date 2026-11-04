import { useState } from 'react'
import { Button, Empty, Tag } from 'antd'
import type { BusinessReviewFinding, CheckResult, DocumentOut } from '@/types'
import { typeLabel } from '@/utils'
import type { GraphNode, SupportNode } from './hooks/useObjectGraph'
import { countRisks, findingsForScopeWithChecks, type RiskFilter } from './reviewRisk'
import './MaterialSidebar.css'

interface Props {
  documents: DocumentOut[]; nodes: GraphNode[]; supports: SupportNode[]; selectedId: number | null
  onSelect: (doc: DocumentOut) => void
  findings?: BusinessReviewFinding[]; current?: boolean; onSelectAll?: () => void
  checks?: CheckResult[]
  onSelectRisk?: (doc: DocumentOut, filter: RiskFilter) => void
}

export default function MaterialSidebar({ documents, nodes, supports, selectedId, onSelect, findings, current = false, checks = [], onSelectAll, onSelectRisk }: Props) {
  const [expanded, setExpanded] = useState(true)
  const facilities = nodes.filter(node => node.kind === 'facility' && node.doc)
  const drawdowns = nodes.filter(node => node.kind === 'drawdown' && node.doc)
  const payments = nodes.filter(node => node.kind === 'payment' && node.doc)
  const used = new Set([...facilities, ...drawdowns, ...payments].map(node => node.doc!.id))
  const supportPayments = new Map<number, Set<number>>()
  const actualSupports = new Map<number, SupportNode>()
  for (const payment of payments) for (const support of payment.matchedSupports ?? []) {
    actualSupports.set(support.doc.id, support)
    const owners = supportPayments.get(support.doc.id) ?? new Set<number>()
    owners.add(payment.doc!.id)
    supportPayments.set(support.doc.id, owners)
    used.add(support.doc.id)
  }
  const sharedSupports = [...actualSupports.values()].filter(item => supportPayments.get(item.doc.id)!.size > 1)
  const others = documents.filter(doc => !used.has(doc.id))
  const riskFor = (doc: DocumentOut) => countRisks(findingsForScopeWithChecks(current ? findings ?? [] : [], checks, { docId: doc.id }))
  const material = (doc: DocumentOut, subtitle?: string) => {
    const risks = riskFor(doc)
    return <div className="mt-row" key={doc.id}>
      <Button type="text" block title={[doc.doc_code, subtitle].filter(Boolean).join(' · ')} className={`msidebar-item${selectedId === doc.id ? ' selected' : ''}`} aria-pressed={selectedId === doc.id} onClick={() => onSelect(doc)}>
        <strong title={doc.doc_code}>{typeLabel(doc.type_code)} {documents.filter(item => item.type_code === doc.type_code).findIndex(item => item.id === doc.id) + 1}</strong>
        {!doc.pdf_file && <Tag>未提供原件</Tag>}
      </Button>
      {current && findings && <div className="mt-risks" aria-label="当前审核风险">
        {(['high', 'medium', 'low', 'unrated'] as const).filter(level => risks[level] > 0).map(level => <button key={level} type="button" className={`mt-risk ${level}`} title={`${level === 'unrated' ? '待判定' : level}：${risks[level]}`} onClick={() => onSelectRisk?.(doc, level)}>{level === 'unrated' ? '待判' : level === 'high' ? '高' : level === 'medium' ? '中' : '低'} {risks[level]}</button>)}
      </div>}
    </div>
  }
  const paymentBranch = (payment: GraphNode) => {
    const candidates = [...new Map((payment.matchedSupports ?? []).filter(item => supportPayments.get(item.doc.id)?.size === 1).map(item => [item.doc.id, item])).values()]
    return <div key={payment.key} className="mt-branch">{material(payment.doc!, payment.subtitle)}{!!candidates.length && <div className="mt-nested"><div className="mt-caption" title="候选关联，尚未核实">候选材料</div>{candidates.map(item => material(item.doc, item.seller ? `候选卖方：${item.seller} · 待核实` : '候选关联 · 待核实'))}</div>}</div>
  }
  const shared = <>{facilities.map(node => material(node.doc!, '同案 FOL · 对应关系待核实'))}{payments.map(paymentBranch)}{!!sharedSupports.length && <div className="mt-nested"><div className="mt-caption" title="候选关联多个支付，归属待核实">同案材料 · 待核实</div>{sharedSupports.map(item => material(item.doc, '候选关联多个支付 · 待核实'))}</div>}</>
  return <div className="material-sidebar mt-sidebar">
    <div className="mt-toolbar"><strong>{new Set(documents.map(doc => doc.id)).size} 份材料</strong><Button size="small" onClick={() => onSelectAll?.()}>全案</Button><Button size="small" onClick={() => setExpanded(value => !value)}>{expanded ? '收起' : '展开'}</Button></div>
    {!documents.length ? <Empty description="暂无材料" /> : expanded && <div className="mt-tree">
      {drawdowns.map(node => <section className="mt-group" key={node.key}>{material(node.doc!, node.subtitle)}{drawdowns.length === 1 && <div className="mt-nested">{shared}</div>}</section>)}
      {drawdowns.length > 1 && (facilities.length + payments.length > 0) && <section className="mt-group"><div className="mt-caption" title="提款归属待核实，共享材料仅展示一次">同案材料 · 待核实</div>{shared}</section>}
      {!drawdowns.length && shared}
      {others.length > 0 && <section className="mt-group"><div className="mt-caption" title="尚未确认材料关联">未归属材料</div>{others.map(doc => material(doc, supports.find(item => item.doc.id === doc.id)?.seller))}</section>}
    </div>}
  </div>
}
