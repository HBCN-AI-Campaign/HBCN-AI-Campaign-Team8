import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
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

const pdfDocument = { numPages: 3, getPage: getPageMock, destroy: destroyMock }

vi.mock('pdfjs-dist', () => ({
  GlobalWorkerOptions: {}, PDFWorker: class { static fromPort() { return new this() }; destroy() {} },
  getDocument: vi.fn(() => ({
    promise: Promise.resolve(pdfDocument),
  })),
}))
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?worker&inline', () => ({ default: class { terminate() {} } }))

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
    pdfDocument.numPages = 3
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

  it('opens the original without a technical BBox warning when coordinates are absent', async () => {
    renderViewer({ source: { doc_code: 'WAYBILL-01', pdf_file: 'uploads/abc/04-dd.pdf', bbox: [] } })
    expect(await screen.findByText('已打开原件，当前引用未记录具体页码。')).toBeTruthy()
    expect(screen.queryByText(/BBox/)).toBeNull()
    expect(screen.getByText('回到命中页')).toBeTruthy()
  })

  it('keeps the saved page without BBox and uses a single initial PDF load', async () => {
    renderViewer({ source: { ...located, page: 2, bbox: null } })
    expect(await screen.findByText('已打开原文第 2 页，当前引用暂无精确框选位置。')).toBeTruthy()
    await waitFor(() => expect(renderMock).toHaveBeenCalled())
    expect(getPageMock).toHaveBeenCalledWith(2)
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[aria-label="原文位置"]')).toBeNull()
  })

  it('renders one readable page in browse mode and navigates 1/2/9/18 in both directions', async () => {
    pdfDocument.numPages = 18
    renderViewer({ mode: 'browse', source: { ...located, page: 1, bbox: null } })
    const renderedPage = async (page: number) => {
      await waitFor(() => expect((screen.getByRole('button', { name: '回到命中页' }) as HTMLButtonElement).disabled).toBe(false))
      expect(document.querySelectorAll('[data-page]')).toHaveLength(1)
      expect(document.querySelectorAll('canvas')).toHaveLength(1)
      expect(document.querySelector('[data-page]')?.getAttribute('data-page')).toBe(String(page))
      expect(document.querySelector('canvas')?.style.width).toBe('760px')
      expect(getPageMock).toHaveBeenLastCalledWith(page)
    }
    const jump = async (page: number) => {
      const picker = screen.getByRole('combobox', { name: '跳转页码' })
      fireEvent.mouseDown(picker)
      fireEvent.change(picker, { target: { value: String(page) } })
      fireEvent.click(await screen.findByTitle(`第 ${page} 页`))
      await renderedPage(page)
    }
    await renderedPage(1)
    expect(getPageMock).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await renderedPage(2)
    await jump(9)
    await jump(18)
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '上一页' }))
    await renderedPage(17)
    fireEvent.click(screen.getByRole('button', { name: '回到命中页' }))
    await renderedPage(1)
    expect((screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('keeps the real box only on its hit page, with the sidebar and download available', async () => {
    const onDownload = vi.fn()
    renderViewer({ sidePanel: <p>当前字段</p>, onDownload })
    await waitFor(() => expect(renderMock).toHaveBeenCalled())
    expect(screen.getByLabelText('原文位置')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(getPageMock).toHaveBeenLastCalledWith(3))
    expect(screen.queryByLabelText('原文位置')).toBeNull()
    await waitFor(() => expect((screen.getByRole('button', { name: '回到命中页' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: '回到命中页' }))
    await waitFor(() => expect(screen.getByLabelText('原文位置')).toBeTruthy())
    expect(screen.getByLabelText('原文识别值与候选').textContent).toBe('当前字段')
    fireEvent.click(screen.getByRole('button', { name: '下载原件' }))
    expect(onDownload).toHaveBeenCalledOnce()
  })

  it('ignores an old page arriving after a fast document switch and renders the current file', async () => {
    let finishOldPage!: (page: Awaited<ReturnType<typeof getPageMock>>) => void
    const oldRender = vi.fn()
    getPageMock.mockImplementationOnce(() => new Promise(resolve => { finishOldPage = resolve }))
    const { rerender } = renderViewer()
    await waitFor(() => expect(getPageMock).toHaveBeenCalledWith(2))
    const next = { ...documents[2], page: 1, bbox: null }
    rerender(<PdfSourceViewer visible source={next} onClose={() => {}} />)
    await waitFor(() => expect(renderMock).toHaveBeenCalled())
    await act(async () => { finishOldPage({
      getViewport: () => ({ width: 612, height: 792 }), render: oldRender,
    }) })
    expect(oldRender).not.toHaveBeenCalled()
    expect(document.querySelector('[data-page]')?.getAttribute('data-page')).toBe('1')
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(2)
  })

  it('cancels a pending render on close and opens the saved page afresh', async () => {
    const cancel = vi.fn()
    renderMock.mockImplementationOnce(() => ({ promise: new Promise<void>(() => {}), cancel }))
    const { rerender } = renderViewer()
    await waitFor(() => expect(renderMock).toHaveBeenCalled())
    rerender(<PdfSourceViewer visible={false} source={located} onClose={() => {}} />)
    expect(cancel).toHaveBeenCalled()
    expect(document.querySelector('canvas')).toBeNull()
    rerender(<PdfSourceViewer visible source={located} onClose={() => {}} />)
    await waitFor(() => expect(renderMock).toHaveBeenCalledTimes(2))
    expect(getPageMock).toHaveBeenLastCalledWith(2)
    expect(document.querySelector('[data-page]')?.getAttribute('data-page')).toBe('2')
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(2)
  })

  it('offers the whole set and reports the chosen document to the caller', async () => {
    const onSelectDocument = vi.fn()
    renderViewer({ mode: 'browse', documents, onSelectDocument })
    await waitFor(() => expect(screen.getByText('材料 2 / 3')).toBeTruthy())
    screen.getByRole('button', { name: '下一份材料' }).click()
    expect(onSelectDocument).toHaveBeenCalledWith(2)
  })

  it('disables the previous button on the first document', async () => {
    renderViewer({ mode: 'browse', documents, source: { ...documents[0], page: 1 } })
    await waitFor(() => expect(screen.getByText('材料 1 / 3')).toBeTruthy())
    expect((screen.getByRole('button', { name: '上一份材料' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('releases the pdf.js document when the modal closes', async () => {
    const { rerender } = renderViewer({ mode: 'browse', documents })
    await waitFor(() => expect(getPageMock).toHaveBeenCalled())
    rerender(
      <PdfSourceViewer visible={false} source={located} mode="browse" documents={documents} onClose={() => {}} />,
    )
    await waitFor(() => expect(destroyMock).toHaveBeenCalled())
  })

  it.each([
    { current: 0, action: '下一份材料', expected: 2 },
    { current: 2, action: '上一份材料', expected: 0 },
  ])('skips missing originals when choosing $action and preserves the original array index', async ({ current, action, expected }) => {
    const mixed = [documents[0], { doc_code: 'NO-ORIGINAL', pdf_file: null }, documents[2]]
    const onSelectDocument = vi.fn()
    renderViewer({ mode: 'browse', documents: mixed, source: { ...mixed[current], page: 1 }, onSelectDocument })
    await waitFor(() => expect(screen.getByText(`材料 ${current + 1} / 3`)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: action }))
    expect(onSelectDocument).toHaveBeenCalledExactlyOnceWith(expected)
  })

  it('disables both directions when surrounding materials have no originals', async () => {
    const mixed = [{ doc_code: 'EMPTY-FIRST', pdf_file: null }, documents[1], { doc_code: 'EMPTY-LAST', pdf_file: null }]
    renderViewer({ mode: 'browse', documents: mixed })
    await waitFor(() => expect(screen.getByText('材料 2 / 3')).toBeTruthy())
    expect((screen.getByRole('button', { name: '上一份材料' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '下一份材料' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('labels and disables missing originals in the document picker', async () => {
    const mixed = [documents[0], { doc_code: 'EMPTY', label: '缺原件材料', pdf_file: null }, documents[2]]
    const onSelectDocument = vi.fn()
    renderViewer({ mode: 'browse', documents: mixed, source: { ...mixed[0], page: 1 }, onSelectDocument })
    fireEvent.mouseDown(screen.getByRole('combobox', { name: '切换原件' }))
    const option = await screen.findByText('缺原件材料（无原件）')
    expect(option.closest('.ant-select-item-option')?.classList.contains('ant-select-item-option-disabled')).toBe(true)
    fireEvent.click(option)
    expect(onSelectDocument).not.toHaveBeenCalled()
  })
})
