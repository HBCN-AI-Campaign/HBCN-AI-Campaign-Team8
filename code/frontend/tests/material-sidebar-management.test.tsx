import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { describe, expect, it, vi } from 'vitest'
import type { DocumentOut, TaskAssociationOut } from '@/types'
import MaterialSidebar from '@/views/task-object/MaterialSidebar'

const documents: DocumentOut[] = [
  { id: 1, doc_code: 'PI-01', type_code: 'PAYMENT_INSTRUCTION', fields: {}, pdf_file: 'pi-01.pdf' },
  { id: 2, doc_code: 'INV-01', type_code: 'INVOICE', fields: {}, pdf_file: 'inv-01.pdf' },
]

const association: TaskAssociationOut = {
  task_code: 'LOCAL-01', required: false, status: 'saved', confirmed: true,
  groups: [{ scope_id: 'LOCAL-01:PI-01', payment_doc_id: 1, payment_doc_code: 'PI-01', material_doc_ids: [2], relations: [] }],
  materials: [{ doc_id: 2, doc_code: 'INV-01', type_code: 'INVOICE', label: '发票 · INV-01', fields: {} }],
  unassigned_document_ids: [],
}

describe('材料栏集中管理', () => {
  it('刷新增加支付指令行时保留已打开面板中未保存的材料选择', async () => {
    const save = vi.fn(async () => {})
    const panel = (value: TaskAssociationOut) => <ConfigProvider theme={{ token: { motion: false } }}><App>
      <MaterialSidebar documents={documents} nodes={[]} supports={[]} selectedId={null} onSelect={vi.fn()}
        association={value} canEditAssociation onSaveAssociation={save} />
    </App></ConfigProvider>
    const view = render(panel(association))
    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    const dialog = within(await screen.findByRole('dialog', { name: '材料关联' }))
    fireEvent.click(await dialog.findByRole('button', { name: /取消关联：发票 · INV-01，PI-01/ }))
    view.rerender(panel({ ...association, groups: [...association.groups,
      { scope_id: 'new-payment', payment_doc_id: 4, payment_doc_code: 'PI-S01', material_doc_ids: [], relations: [] },
    ] }))
    expect(await screen.findByText('支付指令 · PI-S01')).toBeTruthy()
    expect(dialog.queryByRole('button', { name: /取消关联：发票 · INV-01，PI-01/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '保存关联并开始审核' }))
    await waitFor(() => expect(save).toHaveBeenCalledWith({ groups: [
      { payment_doc_id: 1, material_doc_ids: [] }, { payment_doc_id: 4, material_doc_ids: [] },
    ], confirm: true, run_review: true }))
  })

  it('保持材料树用于查看，把替换和移出操作放进管理面板', async () => {
    const replace = vi.fn()
    const remove = vi.fn()
    render(<ConfigProvider theme={{ token: { motion: false } }}><App>
      <MaterialSidebar documents={documents} nodes={[]} supports={[]} selectedId={null} onSelect={vi.fn()}
        association={association} canEditAssociation canManageMaterials
        onAddMaterial={vi.fn()} onReplaceMaterial={replace} onRemoveMaterial={remove}
        onSaveAssociation={vi.fn(async () => {})} onAssociationModeChange={vi.fn(async () => {})} />
    </App></ConfigProvider>)

    const tree = screen.getByRole('tree', { name: '案件材料' })
    expect(screen.queryByRole('button', { name: /替换/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /删除/ })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /调整材料关联/ }))
    fireEvent.click(await screen.findByRole('tab', { name: '材料文件' }))
    expect(await screen.findByText('当前关联：PI-01')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '替换这份材料' }))

    await waitFor(() => expect(replace).toHaveBeenCalledWith(documents[1]))
    expect(remove).not.toHaveBeenCalled()
  })
})
