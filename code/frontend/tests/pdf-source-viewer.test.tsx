import { render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import PdfSourceViewer, { type ViewerDocument } from '@/components/PdfSourceViewer'
import type { FieldSource } from '@/types'
import * as pdfjsLib from 'pdfjs-dist'

const destroyMock = vi.fn()
const renderMock = vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() }))
const getPageMock = vi.fn(async () => ({
  getViewport: ({ scale = 1 }: { scale?: number } = {}) => ({ width: 612 * scale, height: 792 * scale }),
  render: renderMock,
}))

vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {},
  getDocument: vi.fn(() => ({
    promise: Promise.resolve({ numPages: 3, getPage: getPageMock, destroy: destroyMock }),
  })),
}))
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?url', () => ({ default: 'pdf.worker.mjs' }))

// antd Modal only fires afterOpenChange after a motion sequence jsdom never completes,
// so the real component would never start loading a document here.
vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  const React = await import('react')
  const Modal = (props: {
    open?: boolean
    children?: React.ReactNode
    afterOpenChange?: (open: boolean) => void
  }) => {
    const { open, children, afterOpenChange } = props
    const onOpenChange = React.useRef(afterOpenChange)
    onOpenChange.current = afterOpenChange
    React.useEffect(() => {
      if (open) onOpenChange.current?.(true)
    }, [open])
    return open ? React.createElement('div', null, children) : null
  }
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})

const located: FieldSource = {
  doc_code: 'COMMERCIAL_CONTRACT-01',
  pdf_file: 'uploads/abc/02-bb.pdf',
  page: 2,
  bbox: [0.1, 0.2, 0.4, 0.3],
}

const documents: ViewerDocument[] = [
  { doc_code: 'FACILITY_LETTER-01', pdf_file: 'uploads/abc/01-aa.pdf' },
  { doc_code: 'COMMERCIAL_CONTRACT-01', pdf_file: 'uploads/abc/02-bb.pdf' },
  { doc_code: 'PROFORMA_INVOICE-01', pdf_file: 'uploads/abc/03-cc.pdf' },
]

function renderViewer(overrides: Partial<ComponentProps<typeof PdfSourceViewer>> = {}) {
  return render(
    <PdfSourceViewer
      visible
      source={located}
      onClose={() => {}}
      {...overrides}
    />,
  )
}

describe('PdfSourceViewer', () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      setTransform: vi.fn(),
    } as unknown as CanvasRenderingContext2D)
    vi.mocked(pdfjsLib.getDocument).mockClear()
    destroyMock.mockClear()
    getPageMock.mockClear()
    renderMock.mockClear()
  })

  it('shows an error for an old demo path without loading a substitute PDF', async () => {
    renderViewer({ source: { ...located, pdf_file: 'facility_letter.pdf' } })
    expect(await screen.findByText(/原件路径无效/)).toBeTruthy()
    expect(pdfjsLib.getDocument).not.toHaveBeenCalled()
  })

  it('keeps the locate-mode warning when a field has no usable page or box', async () => {
    renderViewer({ source: { doc_code: 'WAYBILL-01', pdf_file: 'uploads/abc/04-dd.pdf', bbox: [] } })
    expect(await screen.findByText(/无法定位：缺少有效页码\/BBox/)).toBeTruthy()
    expect(screen.getByText('回到命中页')).toBeTruthy()
  })

  it('renders one placeholder per page in browse mode', async () => {
    renderViewer({ mode: 'browse', source: { ...located, page: null, bbox: null } })
    // The current page contains the canvas; only the other pages have captions.
    await waitFor(() => expect(document.querySelectorAll('[data-page]')).toHaveLength(3))
    for (const page of [1, 2, 3]) expect(document.querySelector(`[data-page="${page}"]`)).toBeTruthy()
    expect(screen.getByText(/滚动浏览/)).toBeTruthy()
  })

  it('offers the whole set and reports the chosen document to the caller', async () => {
    const onSelectDocument = vi.fn()
    renderViewer({ mode: 'browse', documents, onSelectDocument })
    await waitFor(() => expect(screen.getByText('2 / 3')).toBeTruthy())
    screen.getByRole('button', { name: '下一份' }).click()
    expect(onSelectDocument).toHaveBeenCalledWith(2)
  })

  it('disables the previous button on the first document', async () => {
    renderViewer({ mode: 'browse', documents, source: { ...documents[0], page: 1 } })
    await waitFor(() => expect(screen.getByText('1 / 3')).toBeTruthy())
    expect((screen.getByRole('button', { name: '上一份' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('releases the pdf.js document when the modal closes', async () => {
    const { rerender } = renderViewer({ mode: 'browse', documents })
    await waitFor(() => expect(getPageMock).toHaveBeenCalled())
    rerender(
      <PdfSourceViewer visible={false} source={located} mode="browse" documents={documents} onClose={() => {}} />,
    )
    await waitFor(() => expect(destroyMock).toHaveBeenCalled())
  })
})
