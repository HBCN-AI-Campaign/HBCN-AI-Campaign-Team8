import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import type { MessageInstance } from 'antd/es/message/interface'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import { usePdfLocator } from '@/views/task-object/hooks/usePdfLocator'
import type { FieldSource, TaskDetail } from '@/types'
import { documentUrl } from '@/utils'

const mocks = vi.hoisted(() => ({ getDocument: vi.fn(), getPage: vi.fn(), renderPage: vi.fn(),
  destroy: vi.fn(), download: vi.fn(), info: vi.fn() }))
vi.mock('pdfjs-dist', () => ({ GlobalWorkerOptions: {}, PDFWorker: class { static fromPort() { return new this() }; destroy() {} }, getDocument: mocks.getDocument }))
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?worker&inline', () => ({ default: class { terminate() {} } }))
// Only Modal's unavailable jsdom animation/portal lifecycle is replaced. Viewer,
// locator, its buttons, load/render/cache/error state, and other AntD controls stay real.
vi.mock('antd', async original => {
  const actual = await original<typeof import('antd')>()
  const React = await import('react')
  const Modal = (props: { open?: boolean; title?: React.ReactNode; children?: React.ReactNode;
    afterOpenChange?: (open: boolean) => void; onCancel?: () => void }) => {
    const callback = React.useRef(props.afterOpenChange)
    callback.current = props.afterOpenChange
    React.useEffect(() => { if (props.open) callback.current?.(true) }, [props.open])
    return props.open ? <div role="dialog" aria-label={typeof props.title === 'string' ? props.title : undefined}>
      <button type="button" aria-label="关闭原件" onClick={props.onCancel}>关闭</button>{props.children}
    </div> : null
  }
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})

const fileA = 'uploads/isolated/pv09-original-a.pdf'
const fileB = 'uploads/isolated/pv09-original-b.pdf'
const source: FieldSource = { doc_code: 'COMMERCIAL_CONTRACT-01', pdf_file: fileA,
  page: 2, bbox: [0.1, 0.2, 0.4, 0.3] }
const detail = { id: 91, task_code: 'PV09', status: 'pending', documents: [
  { id: 91, doc_code: source.doc_code, type_code: 'COMMERCIAL_CONTRACT', pdf_file: fileA, fields: {} },
  { id: 92, doc_code: 'PROFORMA_INVOICE-01', type_code: 'PROFORMA_INVOICE', pdf_file: fileB, fields: {} },
] } as TaskDetail
const messages = { info: mocks.info } as unknown as MessageInstance

function Journey() {
  const pdf = usePdfLocator(detail, messages)
  return <>
    <button type="button" onClick={() => pdf.locateRow(source)}>查看字段原文</button>
    <button type="button" onClick={() => pdf.viewDoc(91)}>浏览当前材料</button>
    <output data-testid="selected-original">{pdf.pdfSource?.pdf_file}</output>
    <PdfSourceViewer visible={pdf.pdfVisible} source={pdf.pdfSource} mode={pdf.pdfMode}
      documents={pdf.pdfDocuments} onSelectDocument={pdf.selectDocument} onClose={pdf.close}
      onDownload={() => mocks.download(pdf.pdfSource?.pdf_file)} />
  </>
}
function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App><Journey /></App></ConfigProvider>)
}
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}
function successfulPdf() {
  return { numPages: 3, getPage: mocks.getPage, destroy: mocks.destroy }
}
async function stableInitialError() {
  await screen.findByText(/加载 PDF 失败：PV09临时原件读取失败/)
  // Both source-effect and Modal-afterOpen initial attempts must settle as errors.
  // Success is not enabled until after this phase and the user's explicit retry.
  await act(async () => { await Promise.resolve(); await Promise.resolve() })
  expect(mocks.getDocument).toHaveBeenCalled()
  expect(document.querySelector('canvas')).toBeNull()
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    setTransform: vi.fn(),
  } as unknown as CanvasRenderingContext2D)
  mocks.renderPage.mockImplementation(() => ({ promise: Promise.resolve(), cancel: vi.fn() }))
  mocks.getPage.mockImplementation(async () => ({
    getViewport: ({ scale = 1 } = {}) => ({ width: 600 * scale, height: 800 * scale }),
    render: mocks.renderPage,
  }))
  mocks.getDocument.mockImplementation(() => ({ promise: Promise.reject(new Error('PV09临时原件读取失败')) }))
})

describe('original read failure recovery through the real locator and Viewer', () => {
  it('retries the same failed located original explicitly and actually renders its target page', async () => {
    mount()
    fireEvent.click(screen.getByRole('button', { name: '查看字段原文' }))
    await stableInitialError()
    const dialog = screen.getByRole('dialog', { name: '查看原文' })
    const returnToHit = within(dialog).getByRole('button', { name: '回到命中页' }) as HTMLButtonElement
    expect.soft(returnToHit.disabled).toBe(true)
    const initialCalls = mocks.getDocument.mock.calls.length
    fireEvent.click(returnToHit)
    await act(async () => { await Promise.resolve() })
    // Before the fix this enabled button silently returns without a document.
    expect(mocks.getDocument).toHaveBeenCalledTimes(initialCalls)
    expect(mocks.renderPage).not.toHaveBeenCalled()
    expect(screen.getByText(/PV09临时原件读取失败/)).toBeTruthy()
    const retry = within(dialog).queryByRole('button', { name: '重试读取原件' })
    expect.soft(retry).not.toBeNull()
    if (!retry) return // Preserve the effective before failures, not a null-click fixture error.

    const nextRead = deferred<ReturnType<typeof successfulPdf>>()
    mocks.getDocument.mockImplementation(() => ({ promise: nextRead.promise }))
    fireEvent.click(retry)
    await waitFor(() => expect(mocks.getDocument).toHaveBeenCalledTimes(initialCalls + 1))
    expect(returnToHit.disabled).toBe(true)
    expect(within(dialog).getByRole('button', { name: '下载原件' })).toBeTruthy()
    expect(screen.getByTestId('selected-original').textContent).toBe(fileA)
    await act(async () => { nextRead.resolve(successfulPdf()) })
    await waitFor(() => {
      expect(mocks.getPage).toHaveBeenCalledWith(2)
      expect(mocks.renderPage).toHaveBeenCalled()
      expect(document.querySelector('canvas')?.width).toBeGreaterThan(0)
      expect(returnToHit.disabled).toBe(false)
    })
    expect(screen.queryByText(/PV09临时原件读取失败/)).toBeNull()
    expect(mocks.getDocument.mock.calls.every(([args]) => args.url === documentUrl(fileA))).toBe(true)
    expect(screen.getByTestId('selected-original').textContent).toBe(fileA)
  })

  it('keeps a persistent browse error truthful and leaves download, document switching and close available', async () => {
    mount()
    mocks.getDocument.mockImplementation(() => ({ promise: Promise.reject(new Error('PV09原件读取被拒绝 403')) }))
    fireEvent.click(screen.getByRole('button', { name: '浏览当前材料' }))
    await screen.findByText(/加载 PDF 失败：PV09原件读取被拒绝 403/)
    await act(async () => { await Promise.resolve(); await Promise.resolve() })
    const dialog = screen.getByRole('dialog', { name: '查看原文' })
    const retry = within(dialog).queryByRole('button', { name: '重试读取原件' })
    expect.soft(retry).not.toBeNull()
    if (retry) {
      const initialCalls = mocks.getDocument.mock.calls.length
      fireEvent.click(retry)
      await waitFor(() => expect(mocks.getDocument).toHaveBeenCalledTimes(initialCalls + 1))
      await screen.findByText(/加载 PDF 失败：PV09原件读取被拒绝 403/)
      expect(mocks.getDocument.mock.calls.every(([args]) => args.url === documentUrl(fileA))).toBe(true)
    }
    expect(document.querySelector('canvas')).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: '下载原件' }))
    expect(mocks.download).toHaveBeenCalledExactlyOnceWith(fileA)
    fireEvent.click(within(dialog).getByRole('button', { name: '下一份材料' }))
    await waitFor(() => expect(screen.getByTestId('selected-original').textContent).toBe(fileB))
    await screen.findByText(/加载 PDF 失败：PV09原件读取被拒绝 403/)
    expect(mocks.getDocument).toHaveBeenLastCalledWith(expect.objectContaining({ url: documentUrl(fileB) }))
    expect(mocks.renderPage).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭原件' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(mocks.info).not.toHaveBeenCalled() // These sources exist; no missing-PDF branch was substituted.
  })
})
