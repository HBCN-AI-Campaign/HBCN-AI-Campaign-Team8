import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
import PdfSourceViewer, { type ViewerDocument } from '@/components/PdfSourceViewer'
import type { FieldSource } from '@/types'
import * as pdfjsLib from 'pdfjs-dist'

const destroyMock = vi.fn()
const pdfDocument = { numPages: 3, getPage: vi.fn(), destroy: destroyMock }
const attachments = vi.fn()
const viewerOptions = vi.fn()
const scaleChanges = vi.fn()
const scaleModes = vi.fn()
const modalRenders = vi.fn()

vi.mock('pdfjs-dist', () => ({
  AnnotationMode: { DISABLE: 0, ENABLE: 1, ENABLE_FORMS: 2 },
  AnnotationEditorType: { DISABLE: -1 },
  PDFWorker: class { static fromPort() { return new this() }; destroy() {} },
  getDocument: vi.fn(() => ({ promise: Promise.resolve(pdfDocument) })),
}))
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?worker&inline', () => ({ default: class { terminate() {} } }))
vi.mock('pdfjs-dist/web/pdf_viewer.mjs', () => {
  class EventBus {
    listeners = new Map<string, (event: { pageNumber?: number }) => void>()
    on(name: string, listener: (event: { pageNumber?: number }) => void) { this.listeners.set(name, listener) }
    off(name: string) { this.listeners.delete(name) }
    emit(name: string, event: { pageNumber?: number } = {}) { this.listeners.get(name)?.(event) }
  }

  // Model the integration boundary only. Real geometry and canvas buffering
  // are exercised separately with PDF.js in a browser.
  class PDFViewer {
    pdfDocument: { numPages: number } | null = null
    pagesPromise: Promise<void> | null = null
    private root: HTMLElement
    private scale = 1
    get currentScale() { return this.scale }
    set currentScale(value: number) { this.scale = value; scaleChanges(value) }
    set currentScaleValue(value: string) { scaleModes(value); if (value === 'page-width') this.scale = 1 }
    constructor(private options: { container: HTMLElement; eventBus: EventBus }) {
      viewerOptions(options)
      this.root = options.container.firstElementChild as HTMLElement
    }
    setDocument(doc: { numPages: number } | null) {
      this.pdfDocument = doc
      this.root.replaceChildren()
      if (!doc) return
      attachments(doc)
      this.pagesPromise = Promise.resolve().then(() => {
        if (this.pdfDocument !== doc) return
        for (let page = 1; page <= doc.numPages; page++) {
          const pageDiv = document.createElement('div')
          pageDiv.className = 'page'
          pageDiv.dataset.pageNumber = String(page)
          this.root.append(pageDiv)
        }
        this.options.eventBus.emit('pagesinit')
      })
    }
    getPageView(index: number) {
      const div = this.root.children[index]
      return div ? { div } : undefined
    }
    scrollPageIntoView({ pageNumber }: { pageNumber: number }) {
      if (!this.getPageView(pageNumber - 1)) throw new Error('Page views have not initialized')
      this.options.eventBus.emit('pagechanging', { pageNumber })
    }
  }
  return { EventBus, PDFViewer }
})
vi.mock('pdfjs-dist/web/pdf_viewer.css', () => ({}))

// Reproduce the Modal opening before its scroll container is mounted.
vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  const React = await import('react')
  const Modal = (props: {
    open?: boolean
    children?: React.ReactNode
    afterOpenChange?: (open: boolean) => void
  }) => {
    modalRenders()
    const { open, children } = props
    const [mounted, setMounted] = React.useState(false)
    React.useEffect(() => {
      setMounted(false)
      if (!open) return
      const timer = setTimeout(() => setMounted(true), 0)
      return () => clearTimeout(timer)
    }, [open])
    return open && mounted ? React.createElement('div', null, children) : null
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
    vi.mocked(pdfjsLib.getDocument).mockClear()
    destroyMock.mockClear()
    attachments.mockClear()
    viewerOptions.mockClear()
    scaleChanges.mockClear()
    scaleModes.mockClear()
    modalRenders.mockClear()
  })

  it('renders saved annotation and form appearances while keeping form filling and annotation editing disabled', async () => {
    renderViewer()
    await waitFor(() => expect(attachments).toHaveBeenCalledWith(pdfDocument))
    expect(viewerOptions).toHaveBeenLastCalledWith(expect.objectContaining({
      annotationMode: pdfjsLib.AnnotationMode.ENABLE,
      annotationEditorMode: pdfjsLib.AnnotationEditorType.DISABLE,
    }))
    const loadingOptions = vi.mocked(pdfjsLib.getDocument).mock.calls[0][0] as {
      useWorkerFetch: boolean
      CMapReaderFactory: new () => { fetch(input: { name: string }): Promise<{ cMapData: Uint8Array; isCompressed: boolean }> }
    }
    expect(loadingOptions.useWorkerFetch).toBe(false)
    const fetchMap = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(new Uint8Array([1, 2, 3])))
    try {
      const map = await new loadingOptions.CMapReaderFactory().fetch({ name: 'UniGB-UCS2-H' })
      expect(fetchMap.mock.calls[0][0]).toMatch(/UniGB-UCS2-H.*bcmap/)
      expect(map).toEqual({ cMapData: new Uint8Array([1, 2, 3]), isCompressed: true })
    } finally { fetchMap.mockRestore() }
    expect(await screen.findByLabelText('原文位置')).toBeTruthy()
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
    await waitFor(() => expect(document.querySelector('.pdfViewer')).toBeTruthy())
    await waitFor(() => expect(screen.getByText('第 2 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(1)
    expect(attachments).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[aria-label="原文位置"]')).toBeNull()
  })

  it('supports flanking pages, direct jumps and return to hit across 18 page views', async () => {
    pdfDocument.numPages = 18
    renderViewer({ mode: 'browse', source: { ...located, page: 1, bbox: null } })
    const renderedPage = async (page: number) => {
      await waitFor(() => expect((screen.getByRole('button', { name: '回到命中页' }) as HTMLButtonElement).disabled).toBe(false), { timeout: 5000 })
      expect(document.querySelectorAll('.page')).toHaveLength(18)
      expect(document.querySelector(`.page[data-page-number="${page}"]`)).toBeTruthy()
      expect(screen.getByText(`第 ${page} 页`, { selector: '.ant-select-selection-item' })).toBeTruthy()
    }
    const jump = async (page: number) => {
      const picker = screen.getByRole('combobox', { name: '跳转页码' })
      fireEvent.mouseDown(picker)
      fireEvent.change(picker, { target: { value: String(page) } })
      fireEvent.click(await screen.findByTitle(`第 ${page} 页`))
      await renderedPage(page)
    }
    await renderedPage(1)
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
    expect(await screen.findByLabelText('原文位置')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(document.querySelector('.page[data-page-number="2"] [aria-label="原文位置"]')).toBeTruthy()
    expect(document.querySelector('.page[data-page-number="3"] [aria-label="原文位置"]')).toBeNull()
    await waitFor(() => expect((screen.getByRole('button', { name: '回到命中页' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: '回到命中页' }))
    await waitFor(() => expect(screen.getByLabelText('原文位置')).toBeTruthy())
    expect(screen.getByLabelText('原文识别值与候选').textContent).toBe('当前字段')
    fireEvent.click(screen.getByRole('button', { name: '下载原件' }))
    expect(onDownload).toHaveBeenCalledOnce()
  })

  it('does not attach a document that finishes loading after switching files', async () => {
    let resolveOld!: (doc: typeof pdfDocument) => void
    const old = new Promise<typeof pdfDocument>(resolve => { resolveOld = resolve })
    const cancel = vi.fn()
    const newDoc = { ...pdfDocument, numPages: 2 }
    vi.mocked(pdfjsLib.getDocument)
      .mockReturnValueOnce({ promise: old, destroy: cancel } as unknown as ReturnType<typeof pdfjsLib.getDocument>)
      .mockReturnValueOnce({ promise: Promise.resolve(newDoc) } as unknown as ReturnType<typeof pdfjsLib.getDocument>)
    const { rerender } = renderViewer()
    const next = { ...documents[2], page: 1, bbox: null }
    rerender(<PdfSourceViewer visible source={next} onClose={() => {}} />)
    await waitFor(() => expect(attachments).toHaveBeenCalledWith(newDoc))
    await act(async () => { resolveOld(pdfDocument) })
    expect(attachments).toHaveBeenCalledTimes(1)
    expect(cancel).toHaveBeenCalledOnce()
    expect(document.querySelectorAll('.pdfViewer .page')).toHaveLength(2)
    expect(screen.queryByLabelText('原文位置')).toBeNull()
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(2)
  })

  it('clears the old highlight when another citation opens the same page without coordinates', async () => {
    const { rerender } = renderViewer()
    expect(await screen.findByLabelText('原文位置')).toBeTruthy()
    rerender(<PdfSourceViewer visible source={{ ...located, bbox: null }} onClose={() => {}} />)
    expect(screen.queryByLabelText('原文位置')).toBeNull()
    expect(attachments).toHaveBeenCalledTimes(1)
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(1)
  })

  it('embeds the same viewer beside fields, zooms without reloading, and selects another field by its real source', async () => {
    const { rerender } = renderViewer({ embedded: true, source: { ...located, field_key: 'amount' }, sidePanel: <p>金额与完整条款</p> })
    expect(await screen.findByLabelText('原文位置')).toBeTruthy()
    expect(screen.getByLabelText('原文与识别同屏核对')).toBeTruthy()
    expect(screen.getByLabelText('原文识别值与候选').textContent).toBe('金额与完整条款')
    expect(modalRenders).not.toHaveBeenCalled()
    expect(scaleModes).toHaveBeenCalledWith('page-width')
    fireEvent.click(screen.getByRole('button', { name: '放大' }))
    expect(scaleChanges).toHaveBeenLastCalledWith(1.2)
    fireEvent.click(screen.getByRole('button', { name: '缩小' }))
    expect(scaleChanges).toHaveBeenLastCalledWith(1)
    fireEvent.click(screen.getByRole('button', { name: '适合宽度' }))
    expect(scaleModes).toHaveBeenLastCalledWith('page-width')
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(screen.getByText('第 3 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    // A different field may share the same source region: it must still return
    // the reader from manual page navigation to that field's saved page.
    rerender(<PdfSourceViewer embedded visible source={{ ...located, field_key: 'currency' }} onClose={() => {}} sidePanel={<p>币种字段</p>} />)
    await waitFor(() => expect(screen.getByText('第 2 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(document.querySelector('.page[data-page-number="2"] [aria-label="原文位置"]')).toBeTruthy()
    expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(1)
    expect(attachments).toHaveBeenCalledTimes(1)
    rerender(<PdfSourceViewer embedded visible source={{ ...located, field_key: 'manual_value', bbox: null, page: undefined }} onClose={() => {}} sidePanel={<p>人工更正无位置</p>} />)
    await waitFor(() => expect(screen.getByText('第 1 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(screen.queryByLabelText('原文位置')).toBeNull()
    expect(screen.getByText('已打开原件，当前引用未记录具体页码。')).toBeTruthy()
  })

  it('clears an embedded original on material switch and releases it when hidden', async () => {
    const { rerender } = renderViewer({ embedded: true })
    expect(await screen.findByLabelText('原文位置')).toBeTruthy()
    const next = { ...documents[2], page: 1, bbox: null }
    rerender(<PdfSourceViewer embedded visible source={next} onClose={() => {}} />)
    await waitFor(() => expect(pdfjsLib.getDocument).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getByText('第 1 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(screen.queryByLabelText('原文位置')).toBeNull()
    rerender(<PdfSourceViewer embedded visible={false} source={next} onClose={() => {}} />)
    expect(screen.queryByLabelText('原文与识别同屏核对')).toBeNull()
    expect(document.querySelector('.pdfViewer')).toBeNull()
    await waitFor(() => expect(destroyMock).toHaveBeenCalledTimes(2))
  })

  it('reports an out-of-range citation page rather than claiming to open it or drawing a false box', async () => {
    renderViewer({ embedded: true, source: { ...located, page: 9 } })
    expect(await screen.findByText('引用页码 9 超出原件 3 页，已打开第 3 页，未显示引用框。')).toBeTruthy()
    await waitFor(() => expect(screen.getByText('第 3 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(screen.queryByLabelText('原文位置')).toBeNull()
  })

  it('releases the document on close and restores the saved page after reopening', async () => {
    const { rerender } = renderViewer()
    await waitFor(() => expect(document.querySelector('.pdfViewer')).toBeTruthy())
    rerender(<PdfSourceViewer visible={false} source={located} onClose={() => {}} />)
    expect(document.querySelector('.pdfViewer')).toBeNull()
    rerender(<PdfSourceViewer visible source={located} onClose={() => {}} />)
    await waitFor(() => expect(screen.getByText('第 2 页', { selector: '.ant-select-selection-item' })).toBeTruthy())
    expect(document.querySelector('.page[data-page-number="2"]')).toBeTruthy()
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
    await waitFor(() => expect(document.querySelector('.pdfViewer')).toBeTruthy())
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
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: '切换原件' }))
    const option = await screen.findByText('缺原件材料（无原件）')
    expect(option.closest('.ant-select-item-option')?.classList.contains('ant-select-item-option-disabled')).toBe(true)
    fireEvent.click(option)
    expect(onSelectDocument).not.toHaveBeenCalled()
  })
})
