import { cleanup, renderHook } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { useObjectGraph } from '@/views/task-object/hooks/useObjectGraph'
import type { TaskAssociationOut, TaskDetail } from '@/types'

afterEach(cleanup)

it('uses saved material choices over name matching and clears removed reverse links', () => {
  const task: TaskDetail = { id: 1, task_code: 'local-fixture', borrower: '', drawdown_currency: 'CNY',
    drawdown_amount: null, status: 'pending', result_counts: {}, documents: [
      { id: 1, doc_code: 'PI', type_code: 'PAYMENT_INSTRUCTION', fields: { payee: 'Matching Seller' } },
      { id: 2, doc_code: 'CONTRACT', type_code: 'COMMERCIAL_CONTRACT', fields: { seller: 'Matching Seller' } },
      { id: 3, doc_code: 'INVOICE', type_code: 'PROFORMA_INVOICE', fields: { seller: 'Other Seller' } },
    ] }
  const saved: TaskAssociationOut = { task_code: task.task_code, required: false, status: 'saved',
    confirmed: false, materials: [], unassigned_document_ids: [2], groups: [
      { scope_id: 'pi', payment_doc_id: 1, payment_doc_code: 'PI', material_doc_ids: [3], relations: [] },
    ] }
  const checks: [] = []
  const { result, rerender } = renderHook(({ association }) => useObjectGraph(task, checks, association),
    { initialProps: { association: saved } })
  expect(result.current.nodes.find(node => node.kind === 'payment')?.matchedSupportCodes).toEqual(['INVOICE'])
  expect(result.current.supports.find(item => item.doc.id === 2)?.matchedPaymentCodes).toEqual([])
  rerender({ association: { ...saved, groups: [{ ...saved.groups[0], material_doc_ids: [] }] } })
  expect(result.current.nodes.find(node => node.kind === 'payment')?.matchedSupports).toEqual([])
  expect(result.current.supports.find(item => item.doc.id === 3)?.matchedPaymentCodes).toEqual([])
})
