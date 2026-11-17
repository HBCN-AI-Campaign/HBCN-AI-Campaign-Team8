import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut, TaskDetail } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'
import { documentUrl } from '@/utils'

const mocks = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  fetch: vi.fn(), pdf: vi.fn(), anchor: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(),
  api: { taskDetail: mocks.taskDetail, getResults: mocks.getResults, businessReview: mocks.businessReview },
  http: { get: async () => ({ data: { task_code: 'MD06', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'reviewer' }),
  { getState: () => ({ role: 'reviewer', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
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
  fields: {}, field_sources: {} } as DocumentOut

function mount(documents: DocumentOut[], current = false, sourceFile = oldFile) {
  mocks.taskDetail.mockResolvedValue({ id: 6, task_code: 'MD06', borrower: '历史原件下载隔离客户',
    status: 'pending', documents, result_counts: {} } as TaskDetail)
  mocks.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'MD06', is_current: current,
    findings: [{ ...syntheticFinding('needs_review', 'MD06-source'), rule_name: '历史原件比较',
      evidence: [{ text: '本次引用对应的原件内容', source: {
        doc_code: docCode, pdf_file: sourceFile, page: 1, bbox: [0.1, 0.1, 0.3, 0.3],
      } }] }] })
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/MD06?tab=review']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode="MD06" />
    </MemoryRouter>
  </App></ConfigProvider>)
}

async function downloadOpenedEvidence(expectedFile: string) {
  await screen.findByText('历史原件下载隔离客户')
  const details = await screen.findByRole('button', { name: '深度思考' })
  await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
  fireEvent.click(details)
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  fireEvent.click(await within(dialog).findByText('历史原件比较'))
  fireEvent.click(await within(dialog).findByRole('button', { name: '查看原文' }))
  const viewer = await screen.findByRole('dialog', { name: '查看原文' })
  await waitFor(() => expect(mocks.pdf).toHaveBeenCalledWith(expect.objectContaining({ url: documentUrl(expectedFile) })))
  fireEvent.click(within(viewer).getByRole('button', { name: '下载原件' }))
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

describe('真实TaskView审核引用→原件查看→下载版本接线（隔离API/PDF渲染）', () => {
  it('同编号材料替换后，旧审核看的是旧原件，下载也必须是同一旧原件', async () => {
    mount([currentDocument])
    await downloadOpenedEvidence(oldFile)
    await waitFor(() => expect(mocks.fetch).toHaveBeenCalledWith(documentUrl(oldFile), {
      headers: { Authorization: 'Bearer isolated-token' },
    }))
    expect(mocks.fetch).not.toHaveBeenCalledWith(documentUrl(newFile), expect.anything())
    await waitFor(() => expect(mocks.anchor).toHaveBeenCalledOnce())
  }, 180000)

  it('材料移出当前案后，旧审核仍能下载其获授权的历史原件', async () => {
    mount([])
    await downloadOpenedEvidence(oldFile)
    await waitFor(() => expect(mocks.fetch).toHaveBeenCalledWith(documentUrl(oldFile), expect.anything()))
    await waitFor(() => expect(mocks.anchor).toHaveBeenCalledOnce())
  }, 180000)

  it('当前审核原件下载保持原链，真实读取失败有明确提示', async () => {
    mocks.fetch.mockResolvedValueOnce({ ok: false, status: 403 })
    mount([currentDocument], true, newFile)
    await downloadOpenedEvidence(newFile)
    await waitFor(() => expect(mocks.fetch).toHaveBeenCalledWith(documentUrl(newFile), expect.anything()))
    expect(await screen.findByText('原件下载失败，请确认访问权限及原件是否存在')).toBeTruthy()
    expect(mocks.anchor).not.toHaveBeenCalled()
  }, 180000)
})
