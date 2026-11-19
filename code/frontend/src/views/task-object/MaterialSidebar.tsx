import { useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { Alert, Button, Drawer, Empty, Input, Select, Space, Switch, Tabs, Tooltip } from 'antd'
import { DeleteOutlined, DownOutlined, EyeOutlined, RightOutlined, SettingOutlined } from '@ant-design/icons'
import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, DocumentOut, TaskAssociationOut, TaskAssociationUpdate } from '@/types'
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

export function materialDisplayName(doc: DocumentOut, documents: DocumentOut[]) {
  const sameType = documents.filter(item => item.type_code === doc.type_code)
  const index = sameType.findIndex(item => item.id === doc.id)
  return `${typeLabel(doc.type_code)}${sameType.length > 1 && index >= 0 ? ` ${index + 1}` : ''}`
}

interface Props {
  documents: DocumentOut[]; nodes: GraphNode[]; supports: SupportNode[]; selectedId: number | null
  onSelect: (doc: DocumentOut) => void
  onOpenOriginal?: (doc: DocumentOut) => void
  findings?: BusinessReviewFinding[]; current?: boolean; onSelectAll?: () => void
  checks?: CheckResult[]
  onSelectRisk?: (doc: DocumentOut, filter: RiskFilter) => void
  association?: TaskAssociationOut | null
  reviewScope?: Pick<BusinessReviewRun, 'run_id' | 'is_current' | 'decision_model'> | null
  canEditAssociation?: boolean
  canManageMaterials?: boolean
  onAddMaterial?: () => void
  onReplaceMaterial?: (doc: DocumentOut) => void
  onRemoveMaterial?: (doc: DocumentOut) => void
  associationLoading?: boolean
  associationError?: string
  associationOpenRequest?: number
  onSaveAssociation?: (payload: TaskAssociationUpdate) => Promise<void>
  onAssociationModeChange?: (required: boolean) => Promise<void>
}

export default function MaterialSidebar({ documents, nodes, supports, selectedId, onSelect, onOpenOriginal, onSelectAll,
  association, reviewScope, canEditAssociation = false, associationLoading = false, associationError, associationOpenRequest = 0,
  onSaveAssociation, onAssociationModeChange, canManageMaterials = false, onAddMaterial, onReplaceMaterial, onRemoveMaterial }: Props) {
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set())
  const rowRefs = useRef(new Map<string, HTMLDivElement>())
  const [choices, setChoices] = useState<Record<number, number[]>>({})
  const draggedDocId = useRef<number | null>(null)
  const [saving, setSaving] = useState(false)
  const [changingMode, setChangingMode] = useState(false)
  const [managementOpen, setManagementOpen] = useState(false)
  const [managementTab, setManagementTab] = useState('association')
  const [managementDocId, setManagementDocId] = useState<number | null>(null)
  const [saveError, setSaveError] = useState('')
  useEffect(() => {
    if (associationOpenRequest > 0) { setManagementTab('association'); setManagementOpen(true) }
  }, [associationOpenRequest])
  useEffect(() => {
    if (!managementOpen) setChoices(Object.fromEntries((association?.groups ?? []).map(group => [group.payment_doc_id, [...group.material_doc_ids]])))
  }, [association, managementOpen])
  const editable = canEditAssociation && !!association && !associationLoading && !saving && !changingMode
  const dirty = !!association?.groups.some(group => {
    const current = choices[group.payment_doc_id] ?? group.material_doc_ids
    return current.length !== group.material_doc_ids.length || current.some(id => !group.material_doc_ids.includes(id))
  })
  const waiting = !!association && association.required
    && (association.status === 'awaiting_confirmation' || !association.confirmed)
  // Only a current saved run can describe its comparison coverage. The editable
  // association/tree may already represent a different set of materials.
  const excludedIds = reviewScope?.decision_model.transaction_groups?.unassigned_document_ids
  const excludedDocuments = reviewScope?.is_current === true && Number.isInteger(reviewScope.run_id)
    && (reviewScope.run_id ?? 0) > 0 && Array.isArray(excludedIds) && excludedIds.length > 0
    ? [...new Set(excludedIds)].map(id => {
      const matches = documents.filter(doc => doc.id === id)
      return Number.isInteger(id) && id > 0 && matches.length === 1
        && ['COMMERCIAL_CONTRACT', 'COMMERCIAL_ORDER', 'PROFORMA_INVOICE', 'WAYBILL', 'CUSTOMS_DECLARATION'].includes(matches[0].type_code)
        ? matches[0] : null
    }) : []
  const excludedNames = excludedDocuments.length > 0 && excludedDocuments.every(doc => doc !== null)
    ? excludedDocuments.map(doc => materialDisplayName(doc!, documents)).join('、') : ''

  const tree = useMemo(() => {
    const facilities = nodes.filter(node => node.kind === 'facility' && node.doc)
    const drawdowns = nodes.filter(node => node.kind === 'drawdown' && node.doc)
    const payments = nodes.filter(node => node.kind === 'payment' && node.doc).map(node => {
      const group = association?.groups.find(group => group.payment_doc_id === node.doc!.id)
      if (!group) return node
      const ids = group.material_doc_ids
      return { ...node, associationSaved: true, matchedSupports: supports.filter(item => ids.includes(item.doc.id)) }
    })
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
    const unlinkedSupports = others.filter(doc => supports.some(item => item.doc.id === doc.id))
    const caseMaterials = others.filter(doc => !unlinkedSupports.some(item => item.id === doc.id))
    const material = (doc: DocumentOut, subtitle?: string, note?: string): TreeItem => ({
      key: `doc-${doc.id}`,
      label: [materialDisplayName(doc, documents), subtitle && !typeLabel(doc.type_code).split('/').includes(subtitle) ? subtitle : '', note].filter(Boolean).join(' · '),
      doc,
    })
    const shared = [
      ...facilities.map(node => material(node.doc!)),
      ...payments.map(payment => {
        const candidates = [...new Map((payment.matchedSupports ?? [])
          .filter(item => supportPayments.get(item.doc.id)?.size === 1)
          .map(item => [item.doc.id, item])).values()]
        const children = candidates.map(item => material(item.doc,
          payment.associationSaved ? item.seller : `${item.seller ? `候选卖方：${item.seller}` : '候选关联'}，待核实`))
        return { ...material(payment.doc!, payment.subtitle), children }
      }),
      ...(sharedSupports.length ? [{
        key: 'shared-supports', label: '多笔支付共用材料',
        children: sharedSupports.map(item => material(item.doc, item.seller)),
      }] : []),
    ]
    const roots: TreeItem[] = drawdowns.map(node => material(node.doc!))
    if (drawdowns.length === 1) roots[0] = { ...roots[0], children: shared }
    else if (drawdowns.length > 1 && shared.length) roots.push({ key: 'same-case', label: '同案材料', children: shared })
    else if (!drawdowns.length) roots.push(...shared)
    if (caseMaterials.length) roots.push({
      key: 'case-materials', label: '其他全案材料',
      children: caseMaterials.map(doc => material(doc)),
    })
    if (unlinkedSupports.length || editable) roots.push({
      key: 'unassigned', label: '未关联支付的材料',
      children: unlinkedSupports.map(doc => material(doc, supports.find(item => item.doc.id === doc.id)?.seller)),
    })
    return roots
  }, [documents, nodes, supports, association, choices, editable])

  const term = query.trim().toLocaleLowerCase()
  const filterTree = (items: TreeItem[]): TreeItem[] => items.flatMap(item => {
    const children = item.children ? filterTree(item.children) : undefined
    const matches = `${item.label} ${item.doc?.doc_code ?? ''} ${item.doc?.type_code ?? ''}`.toLocaleLowerCase().includes(term)
    return !term || matches || children?.length ? [{ ...item, children }] : []
  })
  const visibleTree = term ? filterTree(tree) : tree
  const visibleRows: { item: TreeItem; depth: number; parent?: TreeItem; ancestorSiblings: boolean[]; hasNextSibling: boolean }[] = []
  const flatten = (items: TreeItem[], depth = 0, parent?: TreeItem, ancestorSiblings: boolean[] = []) => {
    items.forEach((item, index) => {
      const hasNextSibling = index < items.length - 1
      visibleRows.push({ item, depth, parent, ancestorSiblings, hasNextSibling })
      if (item.children?.length && (term || !collapsed.has(item.key))) {
        flatten(item.children, depth + 1, item, [...ancestorSiblings, hasNextSibling])
      }
    })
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
  const managementDoc = documents.find(document => document.id === managementDocId) ?? null
  const managementDocTargets = managementDoc
    ? association?.groups.filter(group => group.material_doc_ids.includes(managementDoc.id)).map(group => group.payment_doc_code) ?? []
    : []
  const openManagement = (tab = 'association') => {
    setManagementTab(tab)
    setManagementDocId(association?.materials[0]?.doc_id ?? documents[0]?.id ?? null)
    setChoices(Object.fromEntries((association?.groups ?? []).map(group => [group.payment_doc_id, [...group.material_doc_ids]])))
    setSaveError('')
    setManagementOpen(true)
  }
  const saveAssociation = async () => {
    if (!association || !onSaveAssociation) return
    setSaving(true)
    setSaveError('')
    try {
      await onSaveAssociation({ groups: association.groups.map(group => ({
        payment_doc_id: group.payment_doc_id,
        material_doc_ids: choices[group.payment_doc_id] ?? group.material_doc_ids,
      })), confirm: true, run_review: waiting || dirty })
      setManagementOpen(false)
    } catch {
      setSaveError('关联保存未完成，请重试；当前选择已保留。')
    } finally {
      setSaving(false)
    }
  }
  const assignMaterial = (paymentId: number, docId: number) => {
    if (!editable) return
    setChoices(previous => {
      const ids = previous[paymentId] ?? association?.groups.find(group => group.payment_doc_id === paymentId)?.material_doc_ids ?? []
      return ids.includes(docId) ? previous : { ...previous, [paymentId]: [...ids, docId] }
    })
  }
  const removeMaterial = (paymentId: number, docId: number) => {
    if (!editable) return
    setChoices(previous => ({
      ...previous,
      [paymentId]: (previous[paymentId] ?? association?.groups.find(group => group.payment_doc_id === paymentId)?.material_doc_ids ?? [])
        .filter(id => id !== docId),
    }))
  }
  const materialById = new Map((association?.materials ?? []).map(material => [material.doc_id, material]))
  const assignedIds = new Set(Object.values(choices).flat())
  const unassignedMaterials = (association?.materials ?? []).filter(material => !assignedIds.has(material.doc_id))
  const startDragging = (docId: number) => (event: DragEvent<HTMLElement>) => {
    if (!editable) { event.preventDefault(); return }
    event.dataTransfer.setData('text/plain', String(docId))
    event.dataTransfer.effectAllowed = 'copy'
    draggedDocId.current = docId
  }
  const acceptDrop = (paymentId: number) => (event: DragEvent<HTMLElement>) => {
    event.preventDefault()
    const docId = Number(event.dataTransfer.getData('text/plain')) || draggedDocId.current
    if (docId != null) {
      assignMaterial(paymentId, docId)
    }
    draggedDocId.current = null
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
    {excludedNames && <p className="muted">未纳入本次支付比较：{excludedNames}</p>}
    {!documents.length ? <Empty description="暂无材料" /> : <div className="mt-tree" role="tree" aria-label="案件材料">
      {!visibleRows.length && <Empty description="没有匹配的材料" />}
      {visibleRows.map(({ item, depth, parent, ancestorSiblings, hasNextSibling }, index) => {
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
            if (event.target !== event.currentTarget) return
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault()
              if (doc) onSelect(doc)
              else if (hasChildren) toggle(item.key)
              return
            }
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
          <span className="mt-tree-guides" aria-hidden="true">
            {ancestorSiblings.map((continues, guideIndex) => continues && <i key={guideIndex}
              className="mt-tree-guide" style={{ left: 8 + guideIndex * 14 }} />)}
            {depth > 0 && <i className={`mt-tree-guide current${hasNextSibling ? ' continues' : ''}`}
              style={{ left: 8 + (depth - 1) * 14 }} />}
          </span>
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
    {associationError && <Alert type="error" showIcon message={associationError} />}
    {(association || canManageMaterials) && <div className="mt-association-controls">
      {(associationLoading || !canEditAssociation) && association && <span className="muted">{associationLoading ? '处理中，完成后可调整关联。' : '当前为只读查看。'}</span>}
      <Button block icon={<SettingOutlined />} disabled={associationLoading && !canManageMaterials}
        onClick={() => openManagement(association ? 'association' : 'materials')}>调整材料关联</Button>
    </div>}
    <Drawer title="材料关联" open={managementOpen} placement="right" width="min(760px, 94vw)"
      destroyOnClose onClose={() => { if (!saving) setManagementOpen(false) }} maskClosable={!saving} closable={!saving}
      className="mt-management-drawer">
      <Tabs activeKey={managementTab} onChange={setManagementTab} items={[
        ...(association ? [{ key: 'association', label: '关联关系', children: <div className="mt-management-pane">
          <label className="mt-auto-review"><Switch size="small" aria-label="关联完成后自动继续审核" checked={!association.required}
            disabled={!editable || dirty || !onAssociationModeChange} loading={changingMode}
            onChange={async checked => {
              setChangingMode(true)
              try { await onAssociationModeChange?.(!checked) } finally { setChangingMode(false) }
            }} /> 关联完成后自动继续审核</label>
          {!association.groups.length && <Empty description="暂无支付指令" />}
          <div className="mt-association-board">
            <section className="mt-association-unassigned" aria-label="待关联材料"
              onDragOver={event => { if (editable) event.preventDefault() }}>
              <strong>待关联材料 <span>{unassignedMaterials.length}</span></strong>
              {!unassignedMaterials.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有待关联材料" />}
              {unassignedMaterials.map(material => <div key={material.doc_id} className="mt-association-material"
                draggable={editable} onDragStart={startDragging(material.doc_id)} onDragEnd={() => { draggedDocId.current = null }}>
                <span className="mt-association-material-label" title={material.label}>{material.label}</span>
                <Tooltip title={documents.find(doc => doc.id === material.doc_id)?.pdf_file ? '打开原件' : '该材料没有原件 PDF'}>
                  <Button type="text" size="small" aria-label={`打开原件：${material.label}`}
                    disabled={!documents.find(doc => doc.id === material.doc_id)?.pdf_file || !onOpenOriginal}
                    icon={<EyeOutlined />} onClick={() => {
                      const document = documents.find(doc => doc.id === material.doc_id)
                      if (document) onOpenOriginal?.(document)
                    }} />
                </Tooltip>
              </div>)}
            </section>
            <div className="mt-association-payments">
              {association.groups.map(group => {
                const ids = choices[group.payment_doc_id] ?? group.material_doc_ids
                return <section key={group.payment_doc_id} className="mt-association-group"
                  aria-label={`支付指令 ${group.payment_doc_code}`} onDragOver={event => { if (editable) event.preventDefault() }}
                  onDrop={acceptDrop(group.payment_doc_id)}>
                  <strong>支付指令 · {group.payment_doc_code}</strong>
                  {!ids.length && <div className="mt-association-drop-hint">{editable ? ' ' : '暂无关联材料'}</div>}
                  {ids.map(id => {
                    const material = materialById.get(id)
                    const document = documents.find(doc => doc.id === id)
                    const label = material?.label ?? (document ? materialDisplayName(document, documents) : `材料 ${id}`)
                    return <div key={id} className="mt-association-material assigned" draggable={editable}
                      onDragStart={startDragging(id)} onDragEnd={() => { draggedDocId.current = null }}>
                      <span className="mt-association-material-label" title={label}>{label}</span>
                      <Tooltip title={document?.pdf_file ? '打开原件' : '该材料没有原件 PDF'}>
                        <Button type="text" size="small" aria-label={`打开原件：${label}`} disabled={!document?.pdf_file || !onOpenOriginal}
                          icon={<EyeOutlined />} onClick={() => document && onOpenOriginal?.(document)} />
                      </Tooltip>
                      {editable && <Tooltip title="取消此笔支付的关联"><Button type="text" size="small"
                        aria-label={`取消关联：${label}，${group.payment_doc_code}`} icon={<DeleteOutlined />}
                        onClick={() => removeMaterial(group.payment_doc_id, id)} /></Tooltip>}
                    </div>
                  })}
                </section>
              })}
            </div>
          </div>
          {saveError && <Alert type="error" showIcon message={saveError} />}
          {canEditAssociation && <Button type="primary" block loading={saving}
            disabled={!editable || (!dirty && !waiting) || !onSaveAssociation} onClick={() => void saveAssociation()}>
            {dirty && !waiting ? '保存关联并开始审核' : '确认关联并开始审核'}
          </Button>}
        </div> }] : []),
        ...(canManageMaterials ? [{ key: 'materials', label: '材料文件', children: <div className="mt-management-pane">
          <p className="muted">在这里新增、替换或从本案移出材料；从本案移出不会删除历史原件。</p>
          <Button type="primary" block onClick={() => { setManagementOpen(false); onAddMaterial?.() }}>新增材料</Button>
          {!!documents.length && <Select showSearch optionFilterProp="label" aria-label="选择要管理的材料"
            placeholder="选择一份材料" style={{ width: '100%', marginTop: 16 }} value={managementDoc?.id}
            options={documents.map(document => ({ value: document.id, label: `${materialDisplayName(document, documents)} · ${document.doc_code}` }))}
            onChange={setManagementDocId} />}
          {managementDoc && <div className="mt-managed-document">
            <strong>{materialDisplayName(managementDoc, documents)}</strong>
            <span>{managementDoc.doc_code}</span>
            <span>当前关联：{managementDocTargets.length ? managementDocTargets.join('、') : '未关联支付指令或按全案使用'}</span>
            <Space wrap>
              <Button disabled={!canManageMaterials} onClick={() => { setManagementOpen(false); onReplaceMaterial?.(managementDoc) }}>替换这份材料</Button>
              <Button danger disabled={!canManageMaterials} onClick={() => onRemoveMaterial?.(managementDoc)}>从本案移出</Button>
            </Space>
          </div>}
        </div> }] : []),
      ]} />
    </Drawer>
  </div>
}
