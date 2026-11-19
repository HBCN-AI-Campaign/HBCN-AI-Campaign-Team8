import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MaterialSidebar from '@/views/task-object/MaterialSidebar'
import type { DocumentOut, TaskAssociationOut } from '@/types'
import type { GraphNode, SupportNode } from '@/views/task-object/hooks/useObjectGraph'

afterEach(cleanup)
const doc = (id: number, type_code = 'COMMERCIAL_CONTRACT'): DocumentOut => ({ id, type_code, doc_code: `fixture-${id}`, fields: {}, pdf_file: null })
const support = (document: DocumentOut): SupportNode => ({ doc: document, title: '', typeLabel: '', status: 'none', matchedPaymentCodes: ['nonexistent'] })
const payment = (id: number, matchedSupports: SupportNode[]): GraphNode => ({ key: `payment-${id}`, kind: 'payment', level: 3, title: '', status: 'none', doc: doc(id, 'PAYMENT_INSTRUCTION'), matchedSupports })

describe('material candidate navigation (offline)', () => {
  it('shows a candidate shared by payments once, outside both payment branches', () => {
    const candidate = support(doc(3))
    const nodes = [payment(1, [candidate, candidate]), payment(2, [candidate])]
    render(<MaterialSidebar documents={[nodes[0].doc!, nodes[1].doc!, candidate.doc]} nodes={nodes} supports={[candidate]} selectedId={null} onSelect={() => {}} />)
    const materials = screen.getAllByRole('treeitem').filter(row => row.textContent?.includes('商业合同'))
    expect(materials).toHaveLength(1)
    expect(screen.getByText('多笔支付共用材料')).toBeTruthy()
    expect(screen.queryByText('未关联支付的材料')).toBeNull()
  })
  it('keeps unique candidates under payment and stale references accessible as unassigned', () => {
    const unique = support(doc(3)); const stale = support(doc(4))
    const node = payment(1, [unique])
    render(<MaterialSidebar documents={[node.doc!, unique.doc, stale.doc]} nodes={[node]} supports={[unique, stale]} selectedId={null} onSelect={() => {}} />)
    expect(screen.getByText('未关联支付的材料')).toBeTruthy()
    expect(screen.queryByText('未归属材料')).toBeNull()
    expect(screen.getAllByText('无原件')).toHaveLength(3)
    const tree = screen.getByRole('tree')
    expect(tree.querySelector('[aria-level="2"]')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '收起材料树' }))
    expect(screen.queryByText(/商业合同 1/)).toBeNull()
  })

  it('shares a dragged material across payment groups and saves only on confirmation', async () => {
    const material = support({ ...doc(3), pdf_file: 'uploads/original.pdf' })
    const nodes = [payment(1, [material]), payment(2, [])]
    const association: TaskAssociationOut = { task_code: 'fixture', required: false, confirmed: false,
      status: 'saved', materials: [{ doc_id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', label: '合同A', fields: {} }],
      unassigned_document_ids: [], groups: nodes.map((node, i) => ({
        scope_id: String(i), payment_doc_id: node.doc!.id, payment_doc_code: node.doc!.doc_code,
        material_doc_ids: i === 0 ? [3] : [], relations: [],
      })) }
    const save = vi.fn().mockResolvedValue(undefined), open = vi.fn(), select = vi.fn()
    render(<MaterialSidebar documents={[...nodes.map(n => n.doc!), material.doc]} nodes={nodes} supports={[material]}
      association={association} canEditAssociation onSaveAssociation={save} onOpenOriginal={open}
      selectedId={null} onSelect={select} />)
    expect(screen.getByText(/商业合同/).closest('[role="treeitem"]')?.hasAttribute('draggable')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: /打开原件：商业合同/ }))
    expect(open).toHaveBeenCalledWith(material.doc); expect(select).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    const dialog = screen.getByRole('dialog', { name: '材料关联' })
    const source = dialog.querySelector('.mt-association-material')!
    const target = screen.getByRole('region', { name: '支付指令 fixture-2' })
    const dataTransfer = { data: {} as Record<string, string>, effectAllowed: '', dropEffect: '',
      setData(type: string, value: string) { this.data[type] = value },
      getData(type: string) { return this.data[type] ?? '' } }
    fireEvent.dragStart(source, { dataTransfer })
    fireEvent.drop(target, { dataTransfer })
    expect(save).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '保存关联并开始审核' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ confirm: true, run_review: true, groups: [
      { payment_doc_id: 1, material_doc_ids: [3] }, { payment_doc_id: 2, material_doc_ids: [3] },
    ] }))
  })

  it('canceling relation editing keeps the original tree and never saves', async () => {
    const material = support(doc(3)), node = payment(1, [material])
    const association: TaskAssociationOut = { task_code: 'fixture', required: true, confirmed: false,
      status: 'awaiting_confirmation', materials: [{ doc_id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', label: '合同A', fields: {} }],
      unassigned_document_ids: [], groups: [{ scope_id: 'p', payment_doc_id: 1, payment_doc_code: 'P1', material_doc_ids: [3], relations: [] }] }
    const save = vi.fn().mockResolvedValue(undefined)
    render(<MaterialSidebar documents={[node.doc!, material.doc]} nodes={[node]} supports={[material]}
      association={association} canEditAssociation onSaveAssociation={save} selectedId={null} onSelect={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    fireEvent.click(screen.getByRole('button', { name: /close/i }))
    expect(save).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    fireEvent.click(screen.getByRole('button', { name: '确认关联并开始审核' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({ run_review: true, confirm: true })))
  })

  it('exposes add/replace/delete without requiring review results', async () => {
    const item = doc(3), add = vi.fn(), replace = vi.fn(), remove = vi.fn()
    render(<MaterialSidebar documents={[item]} nodes={[]} supports={[support(item)]} selectedId={null}
      onSelect={vi.fn()} canManageMaterials onAddMaterial={add} onReplaceMaterial={replace} onRemoveMaterial={remove} />)
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    fireEvent.click(screen.getByRole('button', { name: '从本案移出' }))
    fireEvent.click(screen.getByRole('button', { name: '替换这份材料' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    fireEvent.click(screen.getByRole('button', { name: '新增材料' }))
    expect(add).toHaveBeenCalledOnce(); expect(replace).toHaveBeenCalledWith(item); expect(remove).toHaveBeenCalledWith(item)
  })

  it('keeps read-only materials undraggable and inverts the auto-continue switch to the existing required flag', async () => {
    const material = support(doc(3)), node = payment(1, [material])
    const association: TaskAssociationOut = { task_code: 'fixture', required: true, confirmed: false,
      status: 'awaiting_confirmation', materials: [], unassigned_document_ids: [], groups: [{
        scope_id: 'p', payment_doc_id: 1, payment_doc_code: 'p', material_doc_ids: [3], relations: [],
      }] }
    const mode = vi.fn().mockResolvedValue(undefined)
    const props = { documents: [node.doc!, material.doc], nodes: [node], supports: [material], selectedId: null,
      onSelect: vi.fn(), association, onAssociationModeChange: mode }
    const { rerender } = render(<MaterialSidebar {...props} />)
    expect(screen.getByText(/商业合同/).closest('[role="treeitem"]')?.hasAttribute('draggable')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    expect(screen.getByRole('switch').getAttribute('aria-checked')).toBe('false')
    expect(screen.getByRole('switch').hasAttribute('disabled')).toBe(true)
    rerender(<MaterialSidebar {...props} canEditAssociation />)
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() => expect(mode).toHaveBeenCalledWith(false))
  })
})
