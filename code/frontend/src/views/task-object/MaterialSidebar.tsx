import { Button, Empty, Tag } from 'antd'
import type { DocumentOut } from '@/types'
import { typeLabel } from '@/utils'
import type { GraphNode, SupportNode } from './hooks/useObjectGraph'

interface Props {
  documents: DocumentOut[]
  nodes: GraphNode[]
  supports: SupportNode[]
  selectedId: number | null
  onSelect: (doc: DocumentOut) => void
}

export default function MaterialSidebar({ documents, nodes, supports, selectedId, onSelect }: Props) {
  const primary = nodes.filter((node) => node.doc)
  const groupedIds = new Set(primary.map((node) => node.doc!.id))
  for (const node of primary) {
    for (const support of node.matchedSupports ?? []) groupedIds.add(support.doc.id)
  }
  const others = documents.filter((doc) => !groupedIds.has(doc.id))
  const material = (doc: DocumentOut, subtitle?: string) => (
    <Button type="text" block className={`material-button${selectedId === doc.id ? ' selected' : ''}`}
      aria-pressed={selectedId === doc.id} onClick={() => onSelect(doc)}>
      <strong title={doc.doc_code}>{typeLabel(doc.type_code)} {documents.filter((item) => item.type_code === doc.type_code).findIndex((item) => item.id === doc.id) + 1}</strong>
      {subtitle && subtitle !== typeLabel(doc.type_code) && <span>{subtitle}</span>}
      {!doc.pdf_file && <Tag>未提供原件</Tag>}
    </Button>
  )
  return (
    <div className="material-sidebar">
      {!documents.length && <Empty description="暂无材料" />}
      {primary.map((node) => (
        <div key={node.key} className="material-group">
          {material(node.doc!, node.subtitle)}
          {node.kind === 'payment' && (
            <div className="material-supports">
              <div className="muted">关联候选 · 待核实</div>
              {node.matchedSupports?.length
                ? node.matchedSupports.map((support) => (
                  <div key={support.doc.id}>{material(support.doc, `卖方：${support.seller}`)}</div>
                ))
                : <p className="muted">暂无关联材料</p>}
            </div>
          )}
        </div>
      ))}
      {others.length > 0 && <div className="material-group">
        <h4>其他材料／待确认关联</h4>
        {others.map((doc) => <div key={doc.id}>
          {material(doc, supports.find((item) => item.doc.id === doc.id)?.seller)}
        </div>)}
      </div>}
    </div>
  )
}
