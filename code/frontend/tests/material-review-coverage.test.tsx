import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MaterialSidebar from '@/views/task-object/MaterialSidebar'
import type { BusinessReviewRun, DocumentOut, TaskAssociationOut } from '@/types'
import type { GraphNode, SupportNode } from '@/views/task-object/hooks/useObjectGraph'

afterEach(cleanup)
const doc = (id: number, type_code = 'COMMERCIAL_CONTRACT'): DocumentOut => ({
  id, doc_code: `SYNTHETIC-${id}`, type_code, fields: {}, pdf_file: `uploads/synthetic-${id}.pdf`,
})
const documents = [doc(1, 'PAYMENT_INSTRUCTION'), doc(2, 'PAYMENT_INSTRUCTION'), doc(3), doc(4), doc(5, 'PROFORMA_INVOICE')]
const supports: SupportNode[] = documents.slice(2).map(document => ({
  doc: document, title: '', typeLabel: '', status: 'none', matchedPaymentCodes: [],
}))
const nodes: GraphNode[] = documents.slice(0, 2).map(document => ({
  key: document.doc_code, kind: 'payment', level: 3, title: '', status: 'none', doc: document,
  matchedSupports: [supports[0]],
}))
const association: TaskAssociationOut = { task_code: 'SYNTHETIC', required: false, confirmed: false,
  status: 'saved', materials: [], unassigned_document_ids: [3], // deliberately differs from saved review
  groups: documents.slice(0, 2).map(document => ({
    scope_id: `payment:${document.doc_code}`, payment_doc_id: document.id,
    payment_doc_code: document.doc_code, material_doc_ids: [3], relations: [],
  })),
}
type Scope = Pick<BusinessReviewRun, 'run_id' | 'is_current' | 'decision_model'>
const scope = (ids: number[]): Scope => ({ run_id: 9, is_current: true,
  decision_model: { status: 'completed', threshold: 0.9, transaction_groups: { unassigned_document_ids: ids } },
})
const props = { documents, nodes, supports, association, selectedId: null, onSelect: vi.fn() }
const notice = () => screen.queryByText(/^未纳入本次支付比较：/)

describe('saved review comparison coverage (offline)', () => {
  it('names only the saved current run exclusions and retains the existing original entry', () => {
    const open = vi.fn(), save = vi.fn()
    render(<MaterialSidebar {...props} reviewScope={scope([4, 5, 4])} onOpenOriginal={open} onSaveAssociation={save} />)
    expect(notice()?.textContent).toBe('未纳入本次支付比较：商业合同 2、形式发票')
    fireEvent.click(screen.getByRole('button', { name: '打开原件：商业合同 2' }))
    expect(open).toHaveBeenCalledWith(documents[3])
    expect(save).not.toHaveBeenCalled()
    expect(props.onSelect).not.toHaveBeenCalled()
  })

  it('removes the list when that run becomes stale instead of using the editable association', () => {
    const saved = scope([4])
    const { rerender } = render(<MaterialSidebar {...props} reviewScope={saved} />)
    expect(notice()).not.toBeNull()
    rerender(<MaterialSidebar {...props} reviewScope={{ ...saved, is_current: false }} />)
    expect(notice()).toBeNull()
    expect(screen.queryByText(/独立检查已完成/)).toBeNull()
  })

  it.each([
    undefined,
    { ...scope([4]), run_id: undefined },
    { ...scope([4]), decision_model: { status: 'completed', threshold: 0.9 } },
    { ...scope([4]), decision_model: { status: 'completed', threshold: 0.9, transaction_groups: {} } },
  ])('does not infer exclusions without a saved run list (%#)', reviewScope => {
    render(<MaterialSidebar {...props} reviewScope={reviewScope} />)
    expect(notice()).toBeNull()
  })

  it.each([[4, 999], [1], [0], [NaN]])('does not show a guessed or partial material identity (%j)', ids => {
    render(<MaterialSidebar {...props} reviewScope={scope(ids)} />)
    expect(notice()).toBeNull()
  })

  it('does not report linked or shared materials when the saved run has no exclusions', () => {
    render(<MaterialSidebar {...props} reviewScope={scope([])} />)
    expect(notice()).toBeNull()
    expect(screen.getByText('多笔支付共用材料')).toBeTruthy()
    // An editable association's unrelated unassigned list is never a review claim.
    expect(association.unassigned_document_ids).toEqual([3])
  })
})
