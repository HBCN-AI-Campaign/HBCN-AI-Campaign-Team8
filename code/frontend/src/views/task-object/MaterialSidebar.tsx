import { useMemo, useRef, useState } from 'react'
import { Button, Empty, Input, Tooltip } from 'antd'
import { DownOutlined, EyeOutlined, RightOutlined } from '@ant-design/icons'
import type { BusinessReviewFinding, CheckResult, DocumentOut } from '@/types'
import { typeLabel } from '@/utils'
import type { GraphNode, SupportNode } from './hooks/useObjectGraph'
import type { RiskFilter } from './reviewRisk'
import './MaterialSidebar.css'

interface TreeItem {
  key: string
  label: string
  doc?: DocumentOut
  children?: TreeItem[]
}

interface Props {
  documents: DocumentOut[]; nodes: GraphNode[]; supports: SupportNode[]; selectedId: number | null
  onSelect: (doc: DocumentOut) => void
  onOpenOriginal?: (doc: DocumentOut) => void
  findings?: BusinessReviewFinding[]; current?: boolean; onSelectAll?: () => void
  checks?: CheckResult[]
  onSelectRisk?: (doc: DocumentOut, filter: RiskFilter) => void
}

export default function MaterialSidebar({ documents, nodes, supports, selectedId, onSelect, onOpenOriginal, onSelectAll }: Props) {
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set())
  const rowRefs = useRef(new Map<string, HTMLDivElement>())

  const tree = useMemo(() => {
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
    const sharedSupports = [...actualSupports.values()].filter(item => (supportPayments.get(item.doc.id)?.size ?? 0) > 1)
    const others = documents.filter(doc => !used.has(doc.id))
    const material = (doc: DocumentOut, label?: string): TreeItem => ({
      key: `doc-${doc.id}`,
      label: label || `${typeLabel(doc.type_code)} · ${doc.doc_code}`,
      doc,
    })
    const shared = [
      ...facilities.map(node => material(node.doc!, `${typeLabel(node.doc!.type_code)} · ${node.doc!.doc_code} · 同案 FOL，待核实`)),
      ...payments.map(payment => {
        const candidates = [...new Map((payment.matchedSupports ?? [])
          .filter(item => supportPayments.get(item.doc.id)?.size === 1)
          .map(item => [item.doc.id, item])).values()]
        const children = candidates.map(item => material(item.doc,
          `${typeLabel(item.doc.type_code)} · ${item.doc.doc_code}${payment.associationSaved ? '' : `${item.seller ? ` · 候选卖方：${item.seller}` : ' · 候选关联'}，待核实`}`))
        return { ...material(payment.doc!, `${typeLabel(payment.doc!.type_code)} · ${payment.doc!.doc_code}${payment.subtitle ? ` · ${payment.subtitle}` : ''}`), children }
      }),
      ...(sharedSupports.length ? [{
        key: 'shared-supports', label: '多个支付共有的候选材料 · 待核实',
        children: sharedSupports.map(item => material(item.doc, `${typeLabel(item.doc.type_code)} · ${item.doc.doc_code}`)),
      }] : []),
    ]
    const roots: TreeItem[] = drawdowns.map(node => material(node.doc!, node.subtitle || `${typeLabel(node.doc!.type_code)} · ${node.doc!.doc_code}`))
    if (drawdowns.length === 1) roots[0] = { ...roots[0], children: shared }
    else if (drawdowns.length > 1 && shared.length) roots.push({ key: 'same-case', label: '同案材料 · 关联待核实', children: shared })
    else if (!drawdowns.length) roots.push(...shared)
    if (others.length) roots.push({
      key: 'unassigned', label: '未归属材料',
      children: others.map(doc => material(doc, `${typeLabel(doc.type_code)} · ${doc.doc_code}${supports.find(item => item.doc.id === doc.id)?.seller ? ` · ${supports.find(item => item.doc.id === doc.id)?.seller}` : ''}`)),
    })
    return roots
  }, [documents, nodes, supports])

  const term = query.trim().toLocaleLowerCase()
  const filterTree = (items: TreeItem[]): TreeItem[] => items.flatMap(item => {
    const children = item.children ? filterTree(item.children) : undefined
    const matches = `${item.label} ${item.doc?.doc_code ?? ''} ${item.doc?.type_code ?? ''}`.toLocaleLowerCase().includes(term)
    return !term || matches || children?.length ? [{ ...item, children }] : []
  })
  const visibleTree = term ? filterTree(tree) : tree
  const visibleRows: { item: TreeItem; depth: number; parent?: TreeItem }[] = []
  const flatten = (items: TreeItem[], depth = 0, parent?: TreeItem) => {
    for (const item of items) {
      visibleRows.push({ item, depth, parent })
      if (item.children?.length && (term || !collapsed.has(item.key))) flatten(item.children, depth + 1, item)
    }
  }
  flatten(visibleTree)

  const setRowRef = (key: string, node: HTMLDivElement | null) => {
    if (node) rowRefs.current.set(key, node)
    else rowRefs.current.delete(key)
  }
  const toggle = (key: string) => setCollapsed(value => {
    const next = new Set(value)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  })
  const focusRow = (key?: string) => {
    if (key) rowRefs.current.get(key)?.focus()
  }

  return <div className="material-sidebar mt-sidebar">
    <div className="mt-toolbar">
      <strong>{new Set(documents.map(doc => doc.id)).size} 份材料</strong>
      <Input.Search aria-label="搜索材料" placeholder="搜索材料" allowClear size="small" value={query} onChange={event => setQuery(event.target.value)} />
      <Button size="small" onClick={() => onSelectAll?.()}>全案</Button>
      <Button size="small" aria-label={collapsed.size ? '展开材料树' : '收起材料树'} onClick={() => setCollapsed(collapsed.size ? new Set() : new Set(visibleRows.filter(row => row.item.children?.length).map(row => row.item.key)))}>
        {collapsed.size ? '展开' : '收起'}
      </Button>
    </div>
    {!documents.length ? <Empty description="暂无材料" /> : <div className="mt-tree" role="tree" aria-label="案件材料">
      {!visibleRows.length && <Empty description="没有匹配的材料" />}
      {visibleRows.map(({ item, depth, parent }, index) => {
        const doc = item.doc
        const selected = Boolean(doc && selectedId === doc.id)
        const hasChildren = Boolean(item.children?.length)
        const isCollapsed = collapsed.has(item.key) && !term
        return <div
          key={item.key}
          ref={node => setRowRef(item.key, node)}
          className={`mt-tree-row${selected ? ' selected' : ''}${doc ? ' material' : ' group'}`}
          role="treeitem"
          aria-level={depth + 1}
          aria-expanded={hasChildren ? !isCollapsed : undefined}
          aria-selected={doc ? selected : undefined}
          tabIndex={selected || (!selectedId && index === 0) ? 0 : -1}
          style={{ paddingInlineStart: 8 + depth * 14 }}
          title={item.label}
          onClick={() => doc && onSelect(doc)}
          onKeyDown={event => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault()
              const target = visibleRows[index + (event.key === 'ArrowDown' ? 1 : -1)]
              if (target) {
                focusRow(target.item.key)
                if (target.item.doc) onSelect(target.item.doc)
              }
            } else if (event.key === 'ArrowRight' && hasChildren) {
              event.preventDefault()
              if (isCollapsed) toggle(item.key)
              else focusRow(item.children?.[0]?.key)
            } else if (event.key === 'ArrowLeft') {
              event.preventDefault()
              if (hasChildren && !isCollapsed) toggle(item.key)
              else focusRow(parent?.key)
            }
          }}
        >
          {hasChildren ? <button type="button" className="mt-caret" aria-label={`${isCollapsed ? '展开' : '收起'}${item.label}`}
            onClick={event => { event.stopPropagation(); toggle(item.key) }}>
            {isCollapsed ? <RightOutlined /> : <DownOutlined />}
          </button> : <span className="mt-caret-placeholder" />}
          <span className="mt-tree-label">{item.label}</span>
          {doc && !doc.pdf_file && <span className="mt-no-original">无原件</span>}
          {doc && <Tooltip title={doc.pdf_file ? '打开原件' : '该材料没有原件 PDF'}>
            <Button type="text" size="small" className="mt-open-original" aria-label={`打开原件：${item.label}`}
              disabled={!doc.pdf_file || !onOpenOriginal}
              onClick={event => { event.stopPropagation(); onOpenOriginal?.(doc) }}
              icon={<EyeOutlined />} />
          </Tooltip>}
        </div>
      })}
    </div>}
  </div>
}
