import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut, FieldSource, TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  parseFiles: vi.fn(), supplementTask: vi.fn(), updateDocFields: vi.fn(), verifyDocumentFields: vi.fn() }))
vi.mock('@/api', () => ({ api, http: { get: async () => ({ data: { task_code: 'MD08',
  required: false, confirmed: true, groups: [], materials: [], events: [] } }) },
  apiErrorMessage: (_: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'operator' }),
  { getState: () => ({ role: 'operator', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
// The main journey verifies the real locator's chosen file after replacement;
// PDF rendering is outside this test. This shell exposes its source boundary.
vi.mock('@/components/PdfSourceViewer', () => ({ default: (props: { visible: boolean;
  source: FieldSource | null; onClose: () => void }) => props.visible ? <section aria-label="原件渲染隔离壳">
    <output>{props.source?.pdf_file}</output><button onClick={props.onClose}>关闭原件渲染隔离壳</button>
  </section> : null }))

import TaskObjectView from '@/views/TaskObjectView'
import Panel from '@/views/task-object/ParsingEvidencePanel'

const field = 'MD08_VALUE'
const oldFile = 'uploads/isolated/md08-old.pdf'
const newFile = 'uploads/isolated/md08-new.pdf'
function material(id = 51, value = '100', pdf: string | null = oldFile): DocumentOut {
  return { id, doc_code: id === 51 ? 'FACILITY_LETTER-01' : 'WAYBILL-01',
    type_code: id === 51 ? 'FACILITY_LETTER' : 'WAYBILL', pdf_file: pdf,
    fields: { [field]: value, _parsing: { fields: { [field]: { machine: {
      key: field, label: id === 51 ? '材料甲金额' : '材料乙金额', value, kind: 'text', confidence: 0,
    } } } } }, field_sources: {},
    field_decisions: { [field]: { working_value: value, verification_status: 'needs_review' } } }
}
function detail(doc: DocumentOut): TaskDetail {
  return { id: 8, task_code: 'MD08', borrower: '草稿原件归属隔离客户', status: 'pending',
    submitted_by: 1, documents: [doc], result_counts: {} } as TaskDetail
}
function input(label = '材料甲金额') { return screen.getByRole('textbox', { name: `${label} 当前值` }) as HTMLTextAreaElement }
function expand(label = '材料甲金额') { fireEvent.click(screen.getByRole('button', { name: `${label} 展开` })) }
beforeEach(() => {
  vi.clearAllMocks()
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'MD08', findings: [], current_supplement_digest: 'before' })
  api.parseFiles.mockResolvedValue({ suggested_task_code: '', suggested_borrower: '', suggested_currency: '',
    suggested_amount: null, parse_run_id: 'isolated-md08', documents: [{ doc_code: 'FACILITY_LETTER-UPLOAD',
      type_code: 'FACILITY_LETTER', type_label: '授信函', source_filename: '替换授信函.pdf', pdf_file: newFile,
      fields: [{ key: field, label: '材料甲金额', value: '900', kind: 'text', confidence: 0, status: 'needs_review' }] }] })
  api.supplementTask.mockResolvedValue({ id: 8, task_code: 'MD08', status: 'pending', needs_recheck: true })
})

describe('主识别页草稿绑定实际原件（离线解析与API）', () => {
  it('全部材料页正常替换后显示新件900，明确新编辑950才保存到当前件', async () => {
    const before = material()
    const replacement = material(51, '900', newFile)
    api.taskDetail.mockResolvedValueOnce(detail(before)).mockResolvedValue(detail(replacement))
    render(<ConfigProvider theme={{ token: { motion: false } }}><App>
      <MemoryRouter initialEntries={['/tasks/MD08?tab=parsing-evidence']}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="MD08" /></MemoryRouter>
    </App></ConfigProvider>)
    await screen.findByRole('button', { name: '材料甲金额 展开' })
    expand()
    fireEvent.change(input(), { target: { value: '200' } })
    expect(screen.getByText('待保存')).toBeTruthy()
    expect(api.updateDocFields).not.toHaveBeenCalled()
    // Real material-tree action stops row selection, retaining the all-docs key.
    fireEvent.click(screen.getByRole('button', { name: /^替换/ }))
    const dialog = await screen.findByRole('dialog', { name: /^替换/ })
    fireEvent.change(dialog.querySelector('input[type="file"]')!, { target: {
      files: [new File(['isolated replacement fixture'], '替换授信函.pdf', { type: 'application/pdf' })],
    } })
    await within(dialog).findByText('识别完成，共 1 份补件单据，尚未保存', {}, { timeout: 10000 })
    const save = within(dialog).getByRole('button', { name: /保存材料与说明/ }) as HTMLButtonElement
    await waitFor(() => expect(save.disabled).toBe(false))
    fireEvent.click(save)
    await waitFor(() => expect(api.supplementTask).toHaveBeenCalledExactlyOnceWith('MD08', expect.objectContaining({
      field_updates: [], documents: [expect.objectContaining({ replaces_doc_code: before.doc_code, pdf_file: newFile, fields: { [field]: '900' } })],
    })))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /^替换/ })).toBeNull())
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(2))
    // Real Panel -> real locator binds the newly read document's actual file.
    fireEvent.click(screen.getByRole('button', { name: '浏览整份原件' }))
    const original = await screen.findByRole('region', { name: '原件渲染隔离壳' })
    expect(within(original).getByText(newFile)).toBeTruthy()
    fireEvent.click(within(original).getByRole('button', { name: '关闭原件渲染隔离壳' }))
    expect(input().value).toBe('900')
    expect(screen.queryByText('待保存')).toBeNull()
    expect(api.updateDocFields).not.toHaveBeenCalled()
    const saved = material(51, '950', newFile)
    api.updateDocFields.mockResolvedValue(detail(saved))
    api.verifyDocumentFields.mockResolvedValue(detail(saved))
    fireEvent.change(input(), { target: { value: '950' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('MD08', 51, [{ field_key: field, value: '950' }]))
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('MD08', 51, [{
      field_key: field, status: 'confirmed', basis_note: '人工核实当前工作值', source_ref: '',
    }]))
    await waitFor(() => expect(screen.queryByText('待保存')).toBeNull())
    expect(input().value).toBe('950')
  }, 180000)

  it('甲换文件只隔离甲的旧稿，乙原件未变仍保留未保存更正', () => {
    const a = material(), b = material(52, '300', 'uploads/isolated/md08-b.pdf')
    const props = { onLocate: vi.fn(), onSaveField: vi.fn() }
    const mounted = render(<Panel documents={[a, b]} {...props} />)
    expand(); expand('材料乙金额')
    fireEvent.change(input(), { target: { value: '200' } })
    fireEvent.change(input('材料乙金额'), { target: { value: '400' } })
    mounted.rerender(<Panel documents={[material(51, '900', newFile), structuredClone(b)]} {...props} />)
    expect(input().value).toBe('900')
    expect(input('材料乙金额').value).toBe('400')
    expect(screen.getAllByText('待保存')).toHaveLength(1)
  })

  it('同PDF普通读取和无PDF记录保持原来的未保存草稿', () => {
    const a = material(), b = material(52, '300', null)
    const props = { onLocate: vi.fn(), onSaveField: vi.fn() }
    const mounted = render(<Panel documents={[a, b]} {...props} />)
    expand(); expand('材料乙金额')
    fireEvent.change(input(), { target: { value: '200' } })
    fireEvent.change(input('材料乙金额'), { target: { value: '400' } })
    const noPdf = structuredClone(b); noPdf.pdf_file = undefined
    mounted.rerender(<Panel documents={[material(51, '150', oldFile), noPdf]} {...props} />)
    expect(input().value).toBe('200')
    expect(input('材料乙金额').value).toBe('400')
    expect(screen.getAllByText('待保存')).toHaveLength(2)
  })
})
