import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MaterialSidebar from '@/views/task-object/MaterialSidebar'
import type { DocumentOut, TaskAssociationOut } from '@/types'
import type { GraphNode, SupportNode } from '@/views/task-object/hooks/useObjectGraph'

afterEach(cleanup)
const docs: DocumentOut[] = [
  { id: 1, type_code: 'PAYMENT_INSTRUCTION', doc_code: 'PI1', fields: {}, pdf_file: 'p1.pdf' },
  { id: 2, type_code: 'PAYMENT_INSTRUCTION', doc_code: 'PI2', fields: {}, pdf_file: 'p2.pdf' },
  { id: 3, type_code: 'COMMERCIAL_CONTRACT', doc_code: 'C1', fields: {}, pdf_file: 'c.pdf' },
]
const support: SupportNode = { doc: docs[2], title: '', typeLabel: '', status: 'none', matchedPaymentCodes: [] }
const nodes: GraphNode[] = docs.slice(0, 2).map(doc => ({ doc, key: doc.doc_code, kind: 'payment', level: 3,
  title: doc.doc_code, status: 'none', matchedSupports: [] }))
const receipt = (ids: number[] = [3]): TaskAssociationOut => ({ task_code: 'LOCAL', required: true,
  status: 'awaiting_confirmation', confirmed: false, unassigned_document_ids: [],
  materials: [{ doc_id: 3, type_code: 'COMMERCIAL_CONTRACT', doc_code: 'C1', label: '合同A', fields: {} }],
  groups: [1, 2].map(id => ({ payment_doc_id: id, payment_doc_code: `PI${id}`, scope_id: `pi${id}`,
    material_doc_ids: id === 1 ? ids : [], relations: [] })) })
const props = { documents: docs, nodes, supports: [support], selectedId: null, onSelect: vi.fn() }
const row = (name: string) => within(screen.getByRole('tree')).getAllByRole('treeitem')
  .find(item => item.getAttribute('title') === name)!
const edit = () => fireEvent.click(screen.getByRole('button', { name: '管理材料' }))
const removeFirst = () => fireEvent.click(screen.getByRole('dialog').querySelector('.ant-select-selection-item-remove')!)

describe('统一材料管理面板', () => {
  it('在同一面板取消材料关联，确认后保存完整支付范围', async () => {
    const save = vi.fn().mockResolvedValue(undefined)
    render(<MaterialSidebar {...props} association={receipt()} canEditAssociation onSaveAssociation={save} />)
    edit(); removeFirst()
    expect(save).not.toHaveBeenCalled()
    expect(screen.getByRole('tree').querySelector('[draggable]')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '确认关联并开始审核' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ confirm: true, run_review: true,
      groups: [{ payment_doc_id: 1, material_doc_ids: [] }, { payment_doc_id: 2, material_doc_ids: [] }] }))
  })
  it('同一份材料可供两笔支付共享，不互相移动', async () => {
    const save = vi.fn().mockResolvedValue(undefined)
    render(<MaterialSidebar {...props} association={receipt()} canEditAssociation onSaveAssociation={save} />)
    edit()
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'PI2的材料' }))
    await waitFor(() => expect(document.querySelector('.ant-select-item-option-content')).toBeTruthy())
    fireEvent.click(document.querySelector('.ant-select-item-option-content')!)
    fireEvent.click(screen.getByRole('button', { name: '确认关联并开始审核' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
      groups: [{ payment_doc_id: 1, material_doc_ids: [3] }, { payment_doc_id: 2, material_doc_ids: [3] }],
    })))
  })
  it('失败保留选择可重试，已确认案不自动重审', async () => {
    const save = vi.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined)
    render(<MaterialSidebar {...props} association={{ ...receipt(), confirmed: true, status: 'confirmed' }} canEditAssociation onSaveAssociation={save} />)
    edit(); removeFirst()
    fireEvent.click(screen.getByRole('button', { name: '保存关联' }))
    await screen.findByText('关联保存未完成，请重试；当前选择已保留。')
    fireEvent.click(screen.getByRole('button', { name: '保存关联' }))
    await waitFor(() => expect(save).toHaveBeenCalledTimes(2))
    expect(save.mock.calls[0]).toEqual(save.mock.calls[1])
    expect(save.mock.calls[0][0].run_review).toBe(false)
  })
  it('原件按钮不改变选择，只读时无修改入口', () => {
    const open = vi.fn(), select = vi.fn()
    render(<MaterialSidebar {...props} onSelect={select} association={receipt()} onOpenOriginal={open} />)
    fireEvent.click(screen.getByRole('button', { name: '打开原件：商业合同' }))
    expect(open).toHaveBeenCalledWith(docs[2]); expect(select).not.toHaveBeenCalled()
    expect(row('商业合同').hasAttribute('draggable')).toBe(false)
    expect(screen.queryByRole('button', { name: '管理材料' })).toBeNull()
  })
  it('自动继续选项仅更改模式，不保存关联或触发审核', async () => {
    const mode = vi.fn().mockResolvedValue(undefined), save = vi.fn()
    render(<MaterialSidebar {...props} association={receipt()} canEditAssociation onSaveAssociation={save} onAssociationModeChange={mode} />)
    expect(screen.queryByRole('switch')).toBeNull()
    edit()
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() => expect(mode).toHaveBeenCalledWith(false))
    expect(save).not.toHaveBeenCalled()
  })
})
