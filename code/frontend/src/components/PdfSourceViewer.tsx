import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Modal, Button, Select, Spin } from 'antd'
import * as pdfjsLib from 'pdfjs-dist'
import 'pdfjs-dist/web/pdf_viewer.css'
// Keep the worker in this frontend bundle: an old tab must not fetch a removed
// content-addressed worker module after a release or reuse a failed fake worker.
import PdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?worker&inline'
import type { PDFDocumentProxy, PDFDocumentLoadingTask } from 'pdfjs-dist'
import type { EventBus, PDFViewer } from 'pdfjs-dist/web/pdf_viewer.mjs'
import type { FieldSource } from '@/types'
import { useAuthStore } from '@/stores/auth'
import { documentUrl } from '@/utils'
import { pdfTextLocation } from './pdfTextLocation'

const SCROLL_MAX_HEIGHT = '72vh'
const bundledCMaps = import.meta.glob<string>('/node_modules/pdfjs-dist/cmaps/*.bcmap', {
  eager: true, query: '?url', import: 'default',
})

// Saved annotations can use non-embedded CJK fonts, including Latin text and
// checkmarks. Resolve their character maps from this release's PDF.js assets.
class BundledCMapReaderFactory {
  async fetch({ name }: { name: string }) {
    const url = bundledCMaps[`/node_modules/pdfjs-dist/cmaps/${name}.bcmap`]
    if (!url) throw new Error(`PDF character map unavailable: ${name}`)
    const response = await fetch(url)
    if (!response.ok) throw new Error(`PDF character map load failed: ${response.status}`)
    return { cMapData: new Uint8Array(await response.arrayBuffer()), isCompressed: true }
  }
}

export interface ViewerDocument {
  doc_code: string
  pdf_file: string | null
  label?: string
}

interface Props {
  embedded?: boolean
  visible: boolean
  source: FieldSource | null
  title?: string
  /** 兼容调用方的定位/浏览意图；两种模式均支持连续浏览和翻页。 */
  mode?: 'locate' | 'browse'
  /** 整套材料。提供后弹窗内可直接切换文档，不必关窗再点下一行 */
  documents?: ViewerDocument[]
  onSelectDocument?: (index: number) => void
  onClose: () => void
  sidePanel?: ReactNode
  onDownload?: () => void
}

function validBox(box: number[] | null | undefined): box is number[] {
  return Array.isArray(box) && box.length === 4
    && box.every(value => Number.isFinite(value) && value >= 0 && value <= 1)
    && box[2] > box[0] && box[3] > box[1]
}

function detachDocument(engine: PDFViewer) {
  // PDF.js accepts null to detach the document, despite the 4.x declaration.
  engine.setDocument(null as unknown as PDFDocumentProxy)
}

export default function PdfSourceViewer({
  visible,
  embedded = false,
  source,
  title,
  documents,
  onSelectDocument,
  onClose,
  sidePanel,
  onDownload,
}: Props) {
  const [container, setContainer] = useState<HTMLDivElement | null>(null)
  const [loaded, setLoaded] = useState<{ file: string; doc: PDFDocumentProxy } | null>(null)
  const [viewer, setViewer] = useState<{ engine: PDFViewer; events: EventBus } | null>(null)
  const [readyDoc, setReadyDoc] = useState<PDFDocumentProxy | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [error, setError] = useState('')
  const [curPage, setCurPage] = useState(1)
  const [textBox, setTextBox] = useState<{ doc: PDFDocumentProxy; page: number; quote: string; bbox: number[] } | null>(null)
  const highlightRef = useRef<HTMLDivElement | null>(null)
  const initialPositionRef = useRef<string | null>(null)
  const positionedRef = useRef<string | null>(null)

  const pdfFile = source?.pdf_file ?? null
  const doc = visible && pdfFile && loaded?.file === pdfFile ? loaded.doc : null
  const ready = !!doc && doc === readyDoc
  const loading = !!pdfFile && !error && !ready
  const numPages = doc?.numPages ?? 1
  const sourcePage = source?.page
  const hasPage = Number.isInteger(sourcePage) && (sourcePage ?? 0) > 0
  const hitPage = hasPage ? sourcePage! : 1
  const target = Math.min(hitPage, numPages)
  const quote = source?.quote
  const sourceBox = source?.bbox
  const anchor = source as (FieldSource & { cell_id?: string; text_range?: number[] }) | null
  const boundBox = validBox(sourceBox) && Boolean(anchor?.cell_id || anchor?.text_range)
  const bbox = !boundBox && textBox && textBox.doc === doc && textBox.page === hitPage && textBox.quote === quote
    ? textBox.bbox : sourceBox
  const validLocator = hasPage && hitPage <= numPages && validBox(bbox)
  const sourceKey = JSON.stringify([pdfFile, source?.doc_id, source?.doc_code, source?.field_key,
    hitPage, quote, sourceBox, anchor?.cell_id, anchor?.text_range])

  // The Modal mounts its body when first opened. Initialize only after the
  // absolute scroll container exists, and release the viewer's observers on close.
  useEffect(() => {
    if (!visible || !container) return
    const lifetime = new AbortController()
    let session: { engine: PDFViewer; events: EventBus } | null = null
    void import('pdfjs-dist/web/pdf_viewer.mjs').then(({ EventBus, PDFViewer }) => {
      if (lifetime.signal.aborted) return
      const events = new EventBus()
      const options = {
        container, eventBus: events, abortSignal: lifetime.signal,
        // Include saved annotation/form appearances in the original's canvas,
        // without enabling interactive form filling or annotation editing.
        textLayerMode: 0, annotationMode: pdfjsLib.AnnotationMode.ENABLE,
        annotationEditorMode: pdfjsLib.AnnotationEditorType.DISABLE,
      }
      const engine = new PDFViewer(options)
      session = { engine, events }
      setViewer(session)
    }).catch(reason => {
      if (!lifetime.signal.aborted) setError('PDF 查看器初始化失败：' + String(reason?.message || reason))
    })
    return () => {
      lifetime.abort()
      if (session) detachDocument(session.engine)
      setViewer(current => current === session ? null : current)
    }
  }, [visible, container, attempt])

  useEffect(() => {
    if (!visible) return
    setError('')
    setLoaded(null)
    if (!pdfFile) return
    let active = true
    let worker: { port: Worker; bridge?: pdfjsLib.PDFWorker } | undefined
    let task: PDFDocumentLoadingTask | undefined
    let opened: PDFDocumentProxy | undefined
    try {
      const url = documentUrl(pdfFile)
      const token = useAuthStore.getState().token
      worker = { port: new PdfWorker() }
      worker.bridge = pdfjsLib.PDFWorker.fromPort({ port: worker.port })
      task = pdfjsLib.getDocument({
        url, worker: worker.bridge,
        CMapReaderFactory: BundledCMapReaderFactory, useWorkerFetch: false,
        httpHeaders: token ? { Authorization: `Bearer ${token}` } : undefined,
      })
      void task.promise.then(result => {
        if (!active) return
        opened = result
        setLoaded({ file: pdfFile, doc: result })
      }).catch(reason => {
        if (active) setError('加载 PDF 失败：' + String(reason?.message || reason))
      })
    } catch (reason) {
      setError('加载 PDF 失败：' + String((reason as Error)?.message || reason))
    }
    return () => {
      active = false
      const disposeWorker = () => { worker?.bridge?.destroy(); worker?.port.terminate() }
      const destroy = task?.destroy ? () => task!.destroy() : opened ? () => opened!.destroy() : null
      if (destroy) void Promise.resolve().then(destroy).catch(() => {}).finally(disposeWorker)
      else disposeWorker()
    }
  }, [visible, pdfFile, attempt])

  // A document is attached once. pagesinit means the target page view exists.
  // PDF.js then fetches page sizes separately from its canvas rendering queue.
  useEffect(() => {
    if (!viewer || !doc) return
    const { engine, events } = viewer
    let active = true
    positionedRef.current = null
    const onPagesInit = () => {
      engine.currentScaleValue = 'page-width'
      setReadyDoc(doc)
    }
    const onPageChanging = ({ pageNumber }: { pageNumber: number }) => setCurPage(pageNumber)
    events.on('pagesinit', onPagesInit)
    events.on('pagechanging', onPageChanging)
    try {
      engine.setDocument(doc)
      void engine.pagesPromise?.catch((reason: unknown) => {
        if (active) setError('读取页面失败：' + String((reason as Error)?.message || reason))
      })
    } catch (reason) {
      setError('读取页面失败：' + String((reason as Error)?.message || reason))
    }
    return () => {
      active = false
      events.off('pagesinit', onPagesInit)
      events.off('pagechanging', onPageChanging)
      if (engine.pdfDocument === doc) detachDocument(engine)
      setReadyDoc(current => current === doc ? null : current)
    }
  }, [viewer, doc])

  // Native text can refine legacy absent/coarse boxes, never a selected cell/range anchor.
  useEffect(() => {
    let current = true
    setTextBox(null)
    const precise = validBox(sourceBox) && (sourceBox[2] - sourceBox[0]) * (sourceBox[3] - sourceBox[1]) < 0.25
    if (!doc || boundBox || precise || !quote || !hasPage || hitPage > doc.numPages) return
    void doc.getPage(hitPage).then(async page => {
      const content = await page.getTextContent()
      const box = pdfTextLocation(content.items, quote, page.getViewport({ scale: 1 }))
      if (current && box) setTextBox({ doc, page: hitPage, quote, bbox: box })
    }).catch(() => {})
    return () => { current = false }
  }, [doc, hitPage, hasPage, quote, sourceBox, boundBox])

  const drawHighlight = useCallback(() => {
    highlightRef.current?.remove()
    highlightRef.current = null
    if (!ready || !viewer || !validLocator || !validBox(bbox)) return
    const page = viewer.engine.getPageView(hitPage - 1)?.div
    if (!page) return
    const highlight = document.createElement('div')
    highlight.setAttribute('aria-label', '原文位置')
    Object.assign(highlight.style, {
      position: 'absolute', left: `${bbox[0] * 100}%`, top: `${bbox[1] * 100}%`,
      width: `${(bbox[2] - bbox[0]) * 100}%`, height: `${(bbox[3] - bbox[1]) * 100}%`,
      border: '2px solid #ef4444', background: 'rgba(239,68,68,.16)', pointerEvents: 'none', zIndex: '5',
    })
    page.append(highlight)
    highlightRef.current = highlight
  }, [ready, viewer, validLocator, bbox, hitPage])

  const goto = useCallback((page: number, focus = false) => {
    if (!ready || !viewer || !container || page < 1 || page > numPages) return
    viewer.engine.scrollPageIntoView({ pageNumber: page })
    setCurPage(page)
    const match = focus ? highlightRef.current : null
    if (match) {
      const box = match.getBoundingClientRect()
      const bounds = container.getBoundingClientRect()
      container.scrollTop += box.top - bounds.top - container.clientHeight / 3
      if (box.left < bounds.left || box.right > bounds.right) {
        container.scrollLeft += box.left - bounds.left - container.clientWidth / 3
      }
    }
  }, [ready, viewer, container, numPages])

  useEffect(() => {
    drawHighlight()
    if (!ready || !viewer) return
    const onPageRendered = ({ pageNumber }: { pageNumber: number }) => {
      if (pageNumber !== hitPage) return
      drawHighlight()
      if (initialPositionRef.current === sourceKey) goto(target, true)
    }
    viewer.events.on('pagerendered', onPageRendered)
    return () => {
      viewer.events.off('pagerendered', onPageRendered)
      highlightRef.current?.remove()
      highlightRef.current = null
    }
  }, [viewer, ready, hitPage, drawHighlight, sourceKey, target, goto])

  useEffect(() => {
    if (!ready || !viewer || positionedRef.current === sourceKey) return
    positionedRef.current = sourceKey
    initialPositionRef.current = sourceKey
    goto(target, true)
    // Mixed-size placeholders are corrected when PDF.js reads the page metadata.
    void viewer.engine.pagesPromise?.then(() => {
      if (initialPositionRef.current === sourceKey && viewer.engine.pdfDocument === doc) {
        drawHighlight()
        goto(target, true)
        initialPositionRef.current = null
      }
    }).catch(() => {})
  }, [ready, viewer, doc, sourceKey, target, goto, drawHighlight])

  const stopInitialPositioning = () => { initialPositionRef.current = null }
  const navigate = (page: number, focus = false) => {
    stopInitialPositioning()
    goto(page, focus)
  }

  const currentIndex = useMemo(() => {
    if (!documents?.length || !pdfFile) return -1
    return documents.findIndex((doc) => doc.pdf_file === pdfFile)
  }, [documents, pdfFile])

  const previousIndex = documents?.reduce((previous, doc, index) => index < currentIndex && doc.pdf_file ? index : previous, -1) ?? -1
  const nextIndex = currentIndex < 0 ? -1 : documents?.findIndex((doc, index) => index > currentIndex && !!doc.pdf_file) ?? -1

  const switchDocument = (index: number) => {
    if (index < 0 || !documents?.[index]?.pdf_file) return
    onSelectDocument?.(index)
  }

  const content = <>
      {!validLocator && <div style={{ marginBottom: 10, color: '#64748b' }}>
        {hasPage && doc && hitPage > numPages
          ? `引用页码 ${hitPage} 超出原件 ${numPages} 页，已打开第 ${target} 页，未显示引用框。`
          : hasPage
          ? `已打开原文第 ${hitPage} 页，当前引用暂无精确框选位置。`
          : '已打开原件，当前引用未记录具体页码。'}
      </div>}
      <div style={{ display: 'flex', alignItems: 'center', gap: 16, marginBottom: 10, flexWrap: 'wrap' }}>
        {onDownload && <Button size="small" onClick={onDownload}>下载原件</Button>}
        {documents && documents.length > 1 && currentIndex >= 0 ? (
          <Select
            size="small"
            style={{ minWidth: 220 }}
            value={currentIndex}
            onChange={switchDocument}
            aria-label="切换原件"
            options={documents.map((doc, index) => ({
              value: index,
              label: `${doc.label || `原件 ${index + 1}`}${doc.pdf_file ? '' : '（无原件）'}`,
              disabled: !doc.pdf_file,
            }))}
          />
        ) : (
          <span style={{ fontWeight: 600, color: '#334155' }}>{documents?.[currentIndex]?.label || '原件'}</span>
        )}
        {documents && documents.length > 1 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button size="small" disabled={previousIndex < 0} onClick={() => switchDocument(previousIndex)}>
              上一份材料
            </Button>
            <span style={{ fontSize: 13, color: '#64748b' }}>
              材料 {currentIndex + 1} / {documents.length}
            </span>
            <Button size="small" disabled={nextIndex < 0}
              onClick={() => switchDocument(nextIndex)}>
              下一份材料
            </Button>
          </div>
        )}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Button disabled={loading || !ready || curPage <= 1} onClick={() => { navigate(curPage - 1) }}>
            上一页
          </Button>
          <Select
            aria-label="跳转页码"
            value={curPage}
            disabled={loading || !ready}
            style={{ width: 110 }}
            showSearch
            optionFilterProp="label"
            onChange={(page: number) => { navigate(page) }}
            options={Array.from({ length: numPages }, (_, index) => ({ value: index + 1, label: `第 ${index + 1} 页` }))}
          />
          <span style={{ fontSize: 13, color: '#64748b' }}>共 {numPages} 页</span>
          <Button disabled={loading || !ready || curPage >= numPages} onClick={() => { navigate(curPage + 1) }}>
            下一页
          </Button>
          <Button size="small" type="link" disabled={loading || !ready} onClick={() => { navigate(target, true) }}>
            回到命中页
          </Button>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 8, marginBottom: 8 }} aria-label="原件缩放">
        <Button size="small" aria-label="缩小" disabled={!ready} onClick={() => { if (viewer) viewer.engine.currentScale = Math.max(0.25, viewer.engine.currentScale / 1.2) }}>缩小</Button>
        <Button size="small" disabled={!ready} onClick={() => { if (viewer) viewer.engine.currentScaleValue = 'page-width' }}>适合宽度</Button>
        <Button size="small" aria-label="放大" disabled={!ready} onClick={() => { if (viewer) viewer.engine.currentScale = Math.min(4, viewer.engine.currentScale * 1.2) }}>放大</Button>
      </div>
      <div className={sidePanel ? 'pdf-evidence-comparison' : undefined}>
      <Spin spinning={loading}>
        {error || !pdfFile ? (
          <div style={{ padding: 40, color: '#ef4444', fontSize: 14 }}>
            <div>{error || '该字段无原件 PDF，无法定位。'}</div>
            {pdfFile && <Button style={{ marginTop: 12 }} onClick={() => setAttempt(value => value + 1)}>
              重试读取原件
            </Button>}
          </div>
        ) : (
          <div style={{ position: 'relative', height: SCROLL_MAX_HEIGHT, minHeight: 200 }}>
            <div
              ref={setContainer}
              aria-label="原件连续浏览"
              tabIndex={0}
              onWheel={stopInitialPositioning}
              onTouchStart={stopInitialPositioning}
              onPointerDown={stopInitialPositioning}
              onKeyDown={stopInitialPositioning}
              style={{ position: 'absolute', inset: 0, overflow: 'auto', background: '#f1f5f9', borderRadius: 8 }}
            >
              <div className="pdfViewer" style={{ width: 'max-content', minWidth: '100%', padding: '12px 16px' }} />
            </div>
          </div>
        )}
      </Spin>
      {sidePanel && <aside className="pdf-evidence-text" aria-label="原文识别值与候选">{sidePanel}</aside>}
      </div>
    </>
  if (embedded) return visible ? <section className="pdf-source-embedded" aria-label="原文与识别同屏核对">{content}</section> : null
  return <Modal open={visible} title={title || '查看原文'} width={sidePanel ? 'min(1400px, 96vw)' : 820}
    style={{ top: '4vh' }} footer={null} onCancel={onClose} destroyOnHidden>{content}</Modal>
}
