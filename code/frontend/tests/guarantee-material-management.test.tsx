import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import GuaranteeSubjects from '@/review-config/GuaranteeSubjects'
import { reviewConfigApi } from '@/review-config/api'
vi.mock('@/review-config/api', () => ({ reviewConfigApi: { subjects: vi.fn(), saveSubjects: vi.fn() } }))
afterEach(cleanup)
const groups = { subjects: [
  { id: 'A', name: '甲', role: 'personal_guarantee', document_ids: [1] },
  { id: 'B', name: '乙', role: 'personal_guarantee', document_ids: [2] },
], shared_document_ids: [3] }
const docs = [1, 2, 3].map(id => ({ id, doc_code: `DOC-${id}`, type_code: 'NOTE', fields: {}, pdf_file: `${id}.pdf` }))
beforeEach(() => { vi.resetAllMocks(); vi.mocked(reviewConfigApi.subjects).mockResolvedValue(groups) })
it('同一管理入口保留文件操作和按主体、共用材料独立保存', async () => {
  const add = vi.fn(), replace = vi.fn(), remove = vi.fn(), updated = vi.fn()
  vi.mocked(reviewConfigApi.saveSubjects).mockResolvedValue(groups)
  render(<GuaranteeSubjects code="local" documents={docs} canEdit canManageMaterials onAddMaterial={add}
    onReplaceMaterial={replace} onRemoveMaterial={remove} onSelect={vi.fn()} onOpenOriginal={vi.fn()} onUpdated={updated} />)
  await screen.findByText('甲')
  expect(screen.queryByRole('button', { name: '新增材料' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '管理材料' }))
  const drawer = await screen.findByRole('dialog')
  expect(within(drawer).getByRole('button', { name: '新增材料' })).toBeTruthy()
  expect(within(drawer).getByRole('combobox', { name: '主体1材料' })).toBeTruthy()
  expect(within(drawer).getByRole('combobox', { name: '主体2材料' })).toBeTruthy()
  expect(within(drawer).getByRole('combobox', { name: '共用担保材料' })).toBeTruthy()
  fireEvent.click(within(drawer).getByRole('button', { name: '从本案移出' }))
  expect(remove).toHaveBeenCalledWith(docs[0])
  expect(reviewConfigApi.saveSubjects).not.toHaveBeenCalled()
  fireEvent.click(within(drawer).getByRole('button', { name: '保存关联' }))
  await waitFor(() => expect(reviewConfigApi.saveSubjects).toHaveBeenCalledWith('local', groups))
  expect(updated).toHaveBeenCalledOnce()
})
it('文件维护权限不扩大主体关联编辑权限', async () => {
  render(<GuaranteeSubjects code="local" documents={docs} canEdit={false} canManageMaterials onSelect={vi.fn()} onOpenOriginal={vi.fn()} onUpdated={vi.fn()} />)
  await screen.findByText('甲')
  fireEvent.click(screen.getByRole('button', { name: '管理材料' }))
  expect(screen.queryByRole('button', { name: '保存关联' })).toBeNull()
  expect(screen.getByRole('combobox', { name: '主体1材料' }).hasAttribute('disabled')).toBe(true)
})
