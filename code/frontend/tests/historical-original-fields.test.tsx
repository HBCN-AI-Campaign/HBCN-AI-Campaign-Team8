import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut, TaskDetail } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'
import { documentUrl } from '@/utils'

const mocks = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  updateDocFields: vi.fn(), verifyDocumentFields: vi.fn(), fetch: vi.fn(), pdf: vi.fn(), anchor: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(),
  api: { taskDetail: mocks.taskDetail, getResults: mocks.getResults, businessReview: mocks.businessReview, updateDocFields: mocks.updateDocFields, verifyDocumentFields: mocks.verifyDocumentFields },
  http: { get: async () => ({ data: { task_code: 'MD07', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'operator' }),
  { getState: () => ({ role: 'operator', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '隔离材料' }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('pdfjs-dist', () => ({ GlobalWorkerOptions: {}, PDFWorker: class { static fromPort() { return new this() }; destroy() {} }, getDocument: mocks.pdf }))
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?worker&inline', () => ({ default: class { terminate() {} } }))
// Keep the real Viewer and evidence controls. Only jsdom's unavailable Modal
// animation/portal lifecycle is replaced, as in pdf-source-viewer.test.tsx.
vi.mock('antd', async original => {
  const actual = await original<typeof import('antd')>()
  const React = await import('react')
  const Modal = (props: { open?: boolean; title?: React.ReactNode; children?: React.ReactNode;
    afterOpenChange?: (open: boolean) => void }) => {
    const callback = React.useRef(props.afterOpenChange)
    callback.current = props.afterOpenChange
    React.useEffect(() => { if (props.open) callback.current?.(true) }, [props.open])
    return props.open ? <div role="dialog" aria-label={typeof props.title === 'string' ? props.title : undefined}>{props.children}</div> : null
  }
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})

import TaskObjectView from '@/views/TaskObjectView'

const oldFile = 'uploads/isolated/history-before-replacement.pdf'
const newFile = 'uploads/isolated/current-after-replacement.pdf'
const docCode = 'COMMERCIAL_CONTRACT-01'
const currentDocument = { id: 6, doc_code: docCode, type_code: 'COMMERCIAL_CONTRACT', pdf_file: newFile,
  fields: { MD07_AMOUNT: '900', _parsing: { fields: { MD07_AMOUNT: { machine: { key: 'MD07_AMOUNT', label: '材料测试金额', value: '900', kind: 'text', confidence: 0 } } } } }, field_sources: {}, field_decisions: { MD07_AMOUNT: { working_value: '900', verification_status: 'needs_review' } } } as DocumentOut

function mount(documents: DocumentOut[], current = false, sourceFile = oldFile) {
  mocks.taskDetail.mockResolvedValue({ id: 6, task_code: 'MD07', borrower: '历史字段归属隔离客户',
    status: 'pending', documents, result_counts: {} } as TaskDetail)
  mocks.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'MD07', is_current: current,
    findings: [{ ...syntheticFinding('needs_review', 'MD07-source'), rule_name: '历史原件比较',
      evidence: [{ text: '本次引用对应的原件内容', source: {
        doc_code: docCode, pdf_file: sourceFile, page: 1, bbox: [0.1, 0.1, 0.3, 0.3],
      } }] }] })
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/MD07?tab=review']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode="MD07" />
    </MemoryRouter>
  </App></ConfigProvider>)
}

async function openEvidence(expectedFile: string) {
  await screen.findByText('历史字段归属隔离客户')
  const details = await screen.findByRole('button', { name: '深度思考' })
  await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
  fireEvent.click(details)
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  fireEvent.click(await within(dialog).findByText('历史原件比较'))
  fireEvent.click(await within(dialog).findByRole('button', { name: '查看原文' }))
  const viewer = await screen.findByRole('dialog', { name: '查看原文' })
  await waitFor(() => expect(mocks.pdf).toHaveBeenCalledWith(expect.objectContaining({ url: documentUrl(expectedFile) })))
  return viewer
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  mocks.getResults.mockResolvedValue([])
  mocks.fetch.mockResolvedValue({ ok: true, blob: async () => new Blob(['isolated original']) })
  vi.stubGlobal('fetch', mocks.fetch)
  mocks.pdf.mockImplementation(() => ({ promise: Promise.resolve({ numPages: 1, destroy: vi.fn(),
    getPage: async () => ({ getViewport: ({ scale = 1 } = {}) => ({ width: 600 * scale, height: 800 * scale }),
      render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }) }) }) }))
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ setTransform: vi.fn() } as unknown as CanvasRenderingContext2D)
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:isolated-original') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(mocks.anchor)
})

describe('历史原件旁字段归属（真实TaskView/字段面板/保存核实，隔离API）', () => {
  it('替换后旧PDF旁不展示或编辑新材料字段，明确说明历史归属', async () => {
    mount([structuredClone(currentDocument)])
    const viewer = await openEvidence(oldFile)
    const side = within(viewer).getByRole('complementary', { name: '原文识别值与候选' })
    const misplaced = within(side).queryByRole('button', { name: '材料测试金额 展开' })
    if (misplaced) fireEvent.click(misplaced)
    expect(within(side).queryByRole('textbox', { name: '材料测试金额 当前值' })).toBeNull()
    expect(within(side).queryByRole('button', { name: '材料测试金额 展开' })).toBeNull()
    expect(within(side).queryByText('900')).toBeNull()
    expect(within(side).getByText(/不对应当前材料(?:的)?识别字段/)).toBeTruthy()
    expect(mocks.updateDocFields).not.toHaveBeenCalled()
    expect(mocks.verifyDocumentFields).not.toHaveBeenCalled()
  }, 180000)

  it('旧审核但同一PDF仍可查改当前工作值，保存与确认按当前doc.id执行', async () => {
    const document = { ...structuredClone(currentDocument), pdf_file: oldFile }
    mount([document])
    const viewer = await openEvidence(oldFile)
    const side = within(viewer).getByRole('complementary', { name: '原文识别值与候选' })
    fireEvent.click(within(side).getByRole('button', { name: '材料测试金额 展开' }))
    const fresh = structuredClone(document)
    fresh.fields.MD07_AMOUNT = '950'
    fresh.fields._field_edits = [{ field_key: 'MD07_AMOUNT', old_value: '900', value: '950' }]
    fresh.field_decisions!.MD07_AMOUNT.working_value = '950'
    const detail = { id: 6, task_code: 'MD07', borrower: '历史字段归属隔离客户', status: 'pending',
      documents: [fresh], result_counts: {} }
    mocks.updateDocFields.mockResolvedValue(detail)
    mocks.verifyDocumentFields.mockResolvedValue(detail)
    fireEvent.change(within(side).getByRole('textbox', { name: '材料测试金额 当前值' }), { target: { value: '950' } })
    fireEvent.click(within(side).getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(mocks.updateDocFields).toHaveBeenCalledExactlyOnceWith('MD07', 6, [{
      field_key: 'MD07_AMOUNT', value: '950',
    }]))
    await waitFor(() => expect(mocks.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('MD07', 6, [{
      field_key: 'MD07_AMOUNT', status: 'confirmed', basis_note: '人工核实当前工作值', source_ref: '',
    }]))
    await waitFor(() => expect(within(side).queryByText('待保存')).toBeNull())
    expect((within(side).getByRole('textbox', { name: '材料测试金额 当前值' }) as HTMLTextAreaElement).value).toBe('950')
  }, 180000)

  it('材料移除后保留旧PDF及下载，侧栏只说明不对应当前字段', async () => {
    mount([])
    const viewer = await openEvidence(oldFile)
    const side = within(viewer).getByRole('complementary', { name: '原文识别值与候选' })
    expect(within(side).getByText(/不对应当前材料(?:的)?识别字段/)).toBeTruthy()
    expect(within(side).queryByRole('textbox', { name: /当前值/ })).toBeNull()
    fireEvent.click(within(viewer).getByRole('button', { name: '下载原件' }))
    await waitFor(() => expect(mocks.fetch).toHaveBeenCalledWith(documentUrl(oldFile), {
      headers: { Authorization: 'Bearer isolated-token' },
    }))
    await waitFor(() => expect(mocks.anchor).toHaveBeenCalledOnce())
    expect(mocks.updateDocFields).not.toHaveBeenCalled()
    expect(mocks.verifyDocumentFields).not.toHaveBeenCalled()
  }, 180000)
})
