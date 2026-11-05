import { cleanup, renderHook } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { relatedMaterialIds, useObjectGraph } from '@/views/task-object/hooks/useObjectGraph'
import type { BusinessReviewRun, TaskAssociationOut, TaskDetail } from '@/types'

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

it('reads only supported paths rooted at the payment from the current receipt', () => {
  expect([...relatedMaterialIds({ payment_doc_id: '15', relations: [
    { from_doc_id: '15', to_doc_id: '11', association_status: 'supported' },
    { from_doc_id: 12, to_doc_id: 11, association_status: 'supported' },
    { from_doc_id: 15, to_doc_id: 13, association_status: 'uncertain' },
    { from_doc_id: 20, to_doc_id: 21, association_status: 'supported' },
  ] })].sort()).toEqual([11, 12, 15])
  expect([...relatedMaterialIds({ payment_doc_id: 15, material_doc_ids: [], relations: [
    { from_doc_id: 15, to_doc_id: 11, association_status: 'supported' },
  ] })]).toEqual([])
})

it('uses a same-task current review receipt without guessing matching seller names', () => {
  const task = { task_code: 'receipt-fixture', documents: [
    { id: 15, doc_code: 'PI', type_code: 'PAYMENT_INSTRUCTION', fields: { payee: 'Same' } },
    { id: 11, doc_code: 'C', type_code: 'COMMERCIAL_CONTRACT', fields: { seller: 'Other' } },
    { id: 12, doc_code: 'I', type_code: 'PROFORMA_INVOICE', fields: { seller: 'Same' } },
  ] } as TaskDetail
  const review = { task_code: task.task_code, is_current: true, decision_model: { transaction_groups: { groups: [
    { payment_doc_id: 15, relations: [{ from_doc_id: 15, to_doc_id: 11, association_status: 'supported' }] },
  ] } } } as unknown as BusinessReviewRun
  const { result, rerender } = renderHook(({ current }) => useObjectGraph(task, [], null, { ...review, is_current: current }),
    { initialProps: { current: true } })
  expect(result.current.nodes.find(node => node.kind === 'payment')?.matchedSupportCodes).toEqual(['C'])
  rerender({ current: false })
  expect(result.current.nodes.find(node => node.kind === 'payment')?.matchedSupports).toEqual([])
})
