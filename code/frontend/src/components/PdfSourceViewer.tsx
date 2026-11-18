import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Modal, Button, Select, Spin } from 'antd'
import * as pdfjsLib from 'pdfjs-dist'
// Keep the worker in this frontend bundle: an old tab must not fetch a removed
// content-addressed worker module after a release or reuse a failed fake worker.
import PdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?worker&inline'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import type { FieldSource } from '@/types'
import { useAuthStore } from '@/stores/auth'
import { documentUrl } from '@/utils'
import { pdfTextLocation } from './pdfTextLocation'

const RENDER_WIDTH = 760 // 画布 CSS 宽度（高清用 devicePixelRatio 缩放）
const SCROLL_MAX_HEIGHT = '72vh'

export interface ViewerDocument {
  doc_code: string
  pdf_file: string | null
  label?: string
}

interface Props {
  visible: boolean
  source: FieldSource | null
  title?: string
  /** 兼容调用方的定位/浏览意图；两种模式均使用单页翻页。 */
  mode?: 'locate' | 'browse'
  /** 整套材料。提供后弹窗内可直接切换文档，不必关窗再点下一行 */
  documents?: ViewerDocument[]
  onSelectDocument?: (index: number) => void
  onClose: () => void
  sidePanel?: ReactNode
  onDownload?: () => void
}

export default function PdfSourceViewer({
  visible,
  source,
  title,
  documents,
  onSelectDocument,
  onClose,
  sidePanel,
  onDownload,
}: Props) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const pdfDocRef = useRef<PDFDocumentProxy | null>(null)
  const loadedUrlRef = useRef('')
  const workerRef = useRef<{ port: Worker; bridge: pdfjsLib.PDFWorker } | null>(null)
  // canvas 挂载前到达的渲染请求，挂载后补渲染
  const pendingPageRef = useRef<number | null>(null)
  // 正在进行的渲染任务，重新渲染前先取消，避免并发 render 报错
  const renderTaskRef = useRef<RenderTask | null>(null)
  // 用于忽略被取消任务的异常
  const renderSeqRef = useRef(0)
  const pageRequestRef = useRef(0)
  // 切换文档/关闭时递增，作废所有在飞的渲染，避免写进错误的画布
  const docSeqRef = useRef(0)
  const scrollRef = useRef<HTMLDivElement | null>(null)

  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [numPages, setNumPages] = useState(1)
  const [curPage, setCurPage] = useState(1)
  const [cssW, setCssW] = useState(0)
  const [cssH, setCssH] = useState(0)
  const [textBox, setTextBox] = useState<{ file: string; page: number; quote: string; bbox: number[] } | null>(null)

  const pdfFile = source?.pdf_file ?? null

  const destroyDocument = useCallback(() => {
    const doc = pdfDocRef.current
    const worker = workerRef.current
    workerRef.current = null
    pdfDocRef.current = null
    loadedUrlRef.current = ''
    const disposeWorker = () => { worker?.bridge.destroy(); worker?.port.terminate() }
    if (doc) void Promise.resolve(doc.destroy()).catch(() => {}).finally(disposeWorker)
    else disposeWorker()
  }, [])

  // 渲染某一页到 canvas（高清 devicePixelRatio 缩放）
  const renderPage = useCallback(async (pageNum: number) => {
    const pdfDoc = pdfDocRef.current
    if (!pdfDoc) return
    const seq = ++renderSeqRef.current
    const canvas = canvasRef.current
    if (!canvas) {
      // canvas 还没挂载（Modal 刚打开），记下来等挂载后补渲染
      pendingPageRef.current = pageNum
      return
    }
    pendingPageRef.current = null
    // 取消上一个尚未完成的渲染任务，避免同一 canvas 并发 render
    if (renderTaskRef.current) {
      try {
        renderTaskRef.current.cancel()
      } catch {
        /* ignore */
      }
      renderTaskRef.current = null
    }
    const docSeq = docSeqRef.current
    let page
    try {
      page = await pdfDoc.getPage(pageNum)
    } catch (e) {
      if (docSeq === docSeqRef.current && seq === renderSeqRef.current) throw e
      return
    }
    // 等待期间可能已切换文档或关闭弹窗，此时画布已不属于这一页
    if (docSeq !== docSeqRef.current || seq !== renderSeqRef.current) return
    const baseViewport = page.getViewport({ scale: 1 })
    const scale = RENDER_WIDTH / baseViewport.width
    const viewport = page.getViewport({ scale })
    const w = Math.round(viewport.width)
    const h = Math.round(viewport.height)
    setCssW(w)
    setCssH(h)

    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.round(viewport.width * dpr)
    canvas.height = Math.round(viewport.height * dpr)
    canvas.style.width = w + 'px'
    canvas.style.height = h + 'px'
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    const task = page.render({ canvasContext: ctx, viewport })
    renderTaskRef.current = task
    try {
      await task.promise
    } catch (e) {
      // 任务被后续渲染取消时会抛 RenderingCancelledException，忽略
      if (docSeq === docSeqRef.current && seq === renderSeqRef.current
        && (e as { name?: string })?.name !== 'RenderingCancelledException') throw e
    } finally {
      if (renderSeqRef.current === seq) renderTaskRef.current = null
    }
  }, [])

  // canvas callback ref —— 挂载后若有待渲染页则补渲染
  const setCanvas = useCallback(
    (el: HTMLCanvasElement | null) => {
      canvasRef.current = el
      if (el && pendingPageRef.current != null) {
        const docSeq = docSeqRef.current
        void renderPage(pendingPageRef.current).catch((e) => {
          if (docSeq === docSeqRef.current) setError('读取页面失败：' + ((e as Error)?.message || e))
        })
      }
    },
    [renderPage],
  )

  // 加载 PDF（按需切换文档）+ 渲染命中页
  const loadPdf = useCallback(async () => {
    const seq = ++docSeqRef.current
    renderSeqRef.current += 1
    pageRequestRef.current += 1
    renderTaskRef.current?.cancel()
    renderTaskRef.current = null
    pendingPageRef.current = null
    scrollRef.current?.scrollTo?.({ top: 0, left: 0 })
    if (!pdfFile) {
      destroyDocument()
      pendingPageRef.current = null
      setNumPages(1)
      setCssW(0); setCssH(0)
      setError('该字段无原件 PDF，无法定位。')
      setLoading(false)
      return
    }
    setError('')
    setLoading(true)
    try {
      const url = documentUrl(pdfFile)
      if (url !== loadedUrlRef.current) {
        destroyDocument()
        setCssW(0); setCssH(0)
        const token = useAuthStore.getState().token
        const port = new PdfWorker()
        const worker: pdfjsLib.PDFWorker = pdfjsLib.PDFWorker.fromPort({ port })
        workerRef.current = { port, bridge: worker }
        const doc = await pdfjsLib.getDocument({
          url,
          worker,
          httpHeaders: token ? { Authorization: `Bearer ${token}` } : undefined,
        }).promise
        if (seq !== docSeqRef.current) {
          void doc.destroy()
          return
        }
        pdfDocRef.current = doc
        loadedUrlRef.current = url
        setNumPages(doc.numPages)
      }
      if (seq !== docSeqRef.current) return
      const target = Math.max(1, Math.min(source?.page || 1, pdfDocRef.current?.numPages || 1))
      setCurPage(target)
      await renderPage(target)
    } catch (e) {
      if (seq === docSeqRef.current) {
        destroyDocument()
        setError('加载 PDF 失败：' + ((e as Error)?.message || e))
      }
    } finally {
      if (seq === docSeqRef.current) setLoading(false)
    }
  }, [pdfFile, source?.page, renderPage, destroyDocument])

  // source 变化且 Modal 已打开时重新加载（命中页/文件切换）
  useEffect(() => {
    if (visible) loadPdf()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, pdfFile, source?.page])

  // Content reading and geometry are separate. Reuse the actual PDF text layer
  // only when a source box is absent/coarse; ambiguous matches never invent a box.
  useEffect(() => {
    let current = true
    setTextBox(null)
    const box = source?.bbox
    const precise = Array.isArray(box) && box.length === 4
      && box.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
      && box[2] > box[0] && box[3] > box[1]
      && (box[2] - box[0]) * (box[3] - box[1]) < 0.25
    const pageNumber = source?.page
    const quote = source?.quote
    const doc = pdfDocRef.current
    if (!visible || loading || error || precise || !pdfFile || !doc || !quote
      || !Number.isInteger(pageNumber) || !pageNumber || pageNumber < 1 || pageNumber > doc.numPages) return
    void doc.getPage(pageNumber).then(async page => {
      const content = await page.getTextContent()
      const bbox = pdfTextLocation(content.items, quote, page.getViewport({ scale: 1 }))
      if (current && bbox) setTextBox({ file: pdfFile, page: pageNumber, quote, bbox })
    }).catch(() => {}) // Text-layer absence never prevents opening the original page.
    return () => { current = false }
  }, [visible, loading, error, pdfFile, source?.page, source?.quote, source?.bbox])

  useEffect(() => () => {
    docSeqRef.current += 1
    renderSeqRef.current += 1
    renderTaskRef.current?.cancel()
    destroyDocument()
  }, [destroyDocument])

  // 关闭弹窗时释放 pdf.js worker 侧资源
  useEffect(() => {
    if (visible) return
    docSeqRef.current += 1
    renderSeqRef.current += 1
    if (renderTaskRef.current) {
      try {
        renderTaskRef.current.cancel()
      } catch {
        /* ignore */
      }
      renderTaskRef.current = null
    }
    destroyDocument()
    pendingPageRef.current = null
  }, [visible, destroyDocument])

  const goto = async (p: number) => {
    if (p < 1 || p > numPages || !pdfDocRef.current) return
    const docSeq = docSeqRef.current
    const request = ++pageRequestRef.current
    setCurPage(p)
    scrollRef.current?.scrollTo?.({ top: 0, left: 0 })
    setError('')
    setLoading(true)
    try {
      await renderPage(p)
    } catch (e) {
      if (docSeq === docSeqRef.current && request === pageRequestRef.current) {
        setError('读取页面失败：' + ((e as Error)?.message || e))
      }
    } finally {
      if (docSeq === docSeqRef.current && request === pageRequestRef.current) setLoading(false)
    }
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

  // bbox 归一化 0~1（左上角原点）→ CSS 像素定位
  const bbox = textBox?.file === pdfFile && textBox.page === source?.page && textBox.quote === source?.quote
    ? textBox.bbox : source?.bbox
  const validLocator = Number.isInteger(source?.page) && (source?.page ?? 0) > 0
    && Array.isArray(bbox) && bbox.length === 4
    && bbox.every(value => Number.isFinite(value) && value >= 0 && value <= 1)
    && bbox[2] > bbox[0] && bbox[3] > bbox[1]
  const highlightStyle =
    validLocator && bbox && cssW
      ? {
          left: `${bbox[0] * cssW}px`,
          top: `${bbox[1] * cssH}px`,
          width: `${(bbox[2] - bbox[0]) * cssW}px`,
          height: `${(bbox[3] - bbox[1]) * cssH}px`,
        }
      : null

  const hitPage = source?.page ?? 1
  const focusHit = useCallback(() => {
    const scroller = scrollRef.current
    if (!scroller || !validLocator || !bbox || curPage !== hitPage) return
    scroller.scrollTo?.({
      top: Math.max(0, 16 + bbox[1] * cssH - scroller.clientHeight / 3),
      left: Math.max(0, 16 + bbox[0] * cssW - scroller.clientWidth / 3),
    })
  }, [validLocator, bbox, curPage, hitPage, cssH, cssW])
  useEffect(() => {
    if (visible && !loading) focusHit()
  }, [visible, loading, focusHit])

  return (
    <Modal
      open={visible}
      title={title || '查看原文'}
      width={sidePanel ? 'min(1400px, 96vw)' : 820}
      style={{ top: '4vh' }}
      footer={null}
      onCancel={onClose}
      destroyOnHidden
    >
      {!validLocator && <div style={{ marginBottom: 10, color: '#64748b' }}>
        {Number.isInteger(source?.page) && (source?.page ?? 0) > 0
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
          <Button disabled={loading || !pdfDocRef.current || curPage <= 1} onClick={() => { void goto(curPage - 1) }}>
            上一页
          </Button>
          <Select
            aria-label="跳转页码"
            value={curPage}
            disabled={loading || !pdfDocRef.current}
            style={{ width: 110 }}
            showSearch
            optionFilterProp="label"
            onChange={(page: number) => { void goto(page) }}
            options={Array.from({ length: numPages }, (_, index) => ({ value: index + 1, label: `第 ${index + 1} 页` }))}
          />
          <span style={{ fontSize: 13, color: '#64748b' }}>共 {numPages} 页</span>
          <Button disabled={loading || !pdfDocRef.current || curPage >= numPages} onClick={() => { void goto(curPage + 1) }}>
            下一页
          </Button>
          <Button size="small" type="link" disabled={loading || !pdfDocRef.current} onClick={() => { void goto(hitPage) }}>
            回到命中页
          </Button>
        </div>
      </div>

      <div className={sidePanel ? 'pdf-evidence-comparison' : undefined}>
      <Spin spinning={loading}>
        {error ? (
          <div style={{ padding: 40, color: '#ef4444', fontSize: 14 }}>
            <div>{error}</div>
            {pdfFile && <Button style={{ marginTop: 12 }} loading={loading} disabled={loading}
              onClick={() => { void loadPdf() }}>重试读取原件</Button>}
          </div>
        ) : (
          <div
            ref={scrollRef}
            style={{
              maxHeight: SCROLL_MAX_HEIGHT,
              minHeight: 200,
              overflow: 'auto',
              background: '#f1f5f9',
              borderRadius: 8,
              padding: 16,
              display: 'flex',
              // Preserve readable page width when the comparison panel is narrow.
              justifyContent: 'safe center',
            }}
          >
            <div
              data-page={curPage}
              style={{
                position: 'relative',
                width: cssW,
                height: cssH,
                flexShrink: 0,
                boxShadow: '0 2px 12px rgba(0, 0, 0, 0.12)',
                background: '#fff',
              }}
            >
              <canvas ref={setCanvas} />
              {/* 高亮框：仅在命中页展示 */}
              {highlightStyle && curPage === hitPage && (
                <div
                  aria-label="原文位置"
                  style={{
                    position: 'absolute',
                    border: '2px solid #ef4444',
                    background: 'rgba(239, 68, 68, 0.16)',
                    borderRadius: 3,
                    boxShadow: '0 0 0 2px rgba(239, 68, 68, 0.25)',
                    animation: 'pv-pulse 1.1s ease-in-out infinite',
                    pointerEvents: 'none',
                    ...highlightStyle,
                  }}
                />
              )}
            </div>
          </div>
        )}
      </Spin>
      {sidePanel && <aside className="pdf-evidence-text" aria-label="原文识别值与候选">{sidePanel}</aside>}
      </div>
    </Modal>
  )
}
