import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'

const { downloadProcessReport, businessReview, stableResults } = vi.hoisted(() => ({
  downloadProcessReport: vi.fn(),
  businessReview: vi.fn(),
  stableResults: [] as unknown[],
}))

vi.mock('@/api', () => ({
  api: {
    businessReview,
    downloadBusinessReviewProcessReport: downloadProcessReport,
  },
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: (selector: (state: { role: string; displayName: string }) => unknown) =>
    selector({ role: 'reviewer', displayName: '测试审核员' }),
}))

vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))

vi.mock('@/views/task-object/hooks/usePdfLocator', () => ({
  usePdfLocator: () => ({
    pdfVisible: false,
    pdfSource: null,
    pdfMode: 'locate',
    pdfDocuments: [],
    locateRow: vi.fn(),
    locateDocField: vi.fn(),
    viewDoc: vi.fn(),
    browseDocument: vi.fn(),
    selectDocument: vi.fn(),
    close: vi.fn(),
  }),
}))

vi.mock('@/views/task-object/hooks/useSupplement', () => ({
  useSupplement: () => ({
    supping: false,
    suppNote: '',
    setSuppNote: vi.fn(),
    suppDocuments: [],
    setSuppDocuments: vi.fn(),
    parsing: false,
    inputDigest: '',
    fieldVal: (_docCode: string, _key: string, value: unknown) => String(value ?? ''),
    setField: vi.fn(),
    doSupplement: vi.fn(),
  }),
}))

vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))

vi.mock('@/views/task-object/hooks/useChecks', () => ({
  useChecks: () => ({
    detail: {
      task_code: '2026-0006',
      status: 'to_recheck',
      borrower: '测试客户',
      customer_name: '测试客户',
      customer_no: 'C-0006',
      drawdown_currency: 'CNY',
      drawdown_amount: '100',
      documents: [],
      result_counts: {},
    },
    setDetail: vi.fn(),
    results: stableResults,
    loading: false,
    acting: false,
    comment: '',
    setComment: vi.fn(),
    mail: { to: '', subject: '', body: '' },
    setMail: vi.fn(),
    includeAttachments: true,
    setIncludeAttachments: vi.fn(),
    counts: { pass: 0, fail: 0, warn: 0 },
    attachableDocs: [],
    downloadDoc: vi.fn(),
    genMail: vi.fn(),
    mailLanguage: 'en',
    setMailLanguage: vi.fn(),
    downloadMail: vi.fn(),
    copyMail: vi.fn(),
    load: vi.fn(),
    refreshResults: vi.fn(),
    patchFieldValue: vi.fn(),
    doReturn: vi.fn(),
    doComplete: vi.fn(),
  }),
  toRows: (rows: unknown[]) => rows,
}))

import TaskObjectView from '@/views/TaskObjectView'

describe('TaskObjectView report download', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    businessReview.mockResolvedValue({
      is_current: true,
      findings: [],
    })
    downloadProcessReport.mockResolvedValue(new Blob(['report'], { type: 'text/html' }))
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: vi.fn(() => 'blob:test-report'),
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      value: vi.fn(),
    })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  })

  it('calls the process-report API from the enabled final-tab button', async () => {
    render(
      <ConfigProvider>
        <App>
          <MemoryRouter>
            <TaskObjectView taskCode="2026-0006" />
          </MemoryRouter>
        </App>
      </ConfigProvider>,
    )

    await waitFor(() => expect(businessReview).toHaveBeenCalledWith('2026-0006'))
    const finalTab = document.querySelector<HTMLElement>('[data-node-key="final"] [role="tab"]')
    expect(finalTab).not.toBeNull()
    fireEvent.click(finalTab!)

    const button = [...document.querySelectorAll<HTMLButtonElement>('.ant-tabs-tabpane-active button')]
      .find((candidate) => candidate.textContent?.includes('下载审核过程报告（含未决项）'))
    expect(button).toBeDefined()
    expect(button?.disabled).toBe(false)
    fireEvent.click(button!)

    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006'))
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })
})
