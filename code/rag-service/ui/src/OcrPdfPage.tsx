import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Tag } from 'antd'
import * as pdfjsLib from 'pdfjs-dist'
import PdfWorker from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'
import type { OcrBlock, QualityPage } from './api'

pdfjsLib.GlobalWorkerOptions.workerSrc = PdfWorker

type PixelBox = { left: string; top: string; width: string; height: string }

export function mapOcrBoxToPercent(value: unknown, imageWidth: number, imageHeight: number): PixelBox | null {
  if (!Array.isArray(value) || value.length !== 4 || !Number.isInteger(imageWidth) || !Number.isInteger(imageHeight)
    || imageWidth <= 0 || imageHeight <= 0 || !value.every(item => typeof item === 'number' && Number.isFinite(item))) return null
  const [x1, y1, x2, y2] = value as number[]
  if (x1 < 0 || y1 < 0 || x2 > imageWidth || y2 > imageHeight || x2 <= x1 || y2 <= y1) return null
  return {
    left: `${x1 / imageWidth * 100}%`, top: `${y1 / imageHeight * 100}%`,
    width: `${(x2 - x1) / imageWidth * 100}%`, height: `${(y2 - y1) / imageHeight * 100}%`,
  }
}

function blockBox(block: OcrBlock) {
  if (Array.isArray(block.box)) return block.box
  if (!Array.isArray(block.poly) || !block.poly.length || !block.poly.every(point => Array.isArray(point)
    && point.length >= 2 && point.slice(0, 2).every(value => typeof value === 'number' && Number.isFinite(value)))) return null
  const points = block.poly as number[][]
  const xs = points.map(point => point[0]); const ys = points.map(point => point[1])
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)]
}

function blockText(block: OcrBlock) {
  return typeof block.text === 'string' && block.text ? block.text : '（无文字）'
}

export default function OcrPdfPage({ sourceUrl, page }: { sourceUrl: string; page: QualityPage }) {
  const stageRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const pdfRef = useRef<PDFDocumentProxy>()
  const taskRef = useRef<RenderTask>()
  const sequenceRef = useRef(0)
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const [stageWidth, setStageWidth] = useState(0)
  const [pageSize, setPageSize] = useState({ width: 0, height: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [selectedBlock, setSelectedBlock] = useState<number>()
  const extraction = page.extraction
  const rawBlocks = extraction?.ocr_blocks
  const blocks = Array.isArray(rawBlocks) ? rawBlocks.filter((block): block is OcrBlock => Boolean(block) && typeof block === 'object') : []
  const invalidBlockCount = Array.isArray(rawBlocks) ? rawBlocks.length - blocks.length : 0
  const imageWidth = extraction?.ocr_image_width_px
  const imageHeight = extraction?.ocr_image_height_px
  const hasImageDimensions = Number.isInteger(imageWidth) && Number.isInteger(imageHeight)
    && Number(imageWidth) > 0 && Number(imageHeight) > 0
  const hasPixelCoordinates = extraction?.ocr_coordinate_space === 'submitted_image_pixels'
  const usableBoxes = blocks.map(block => hasPixelCoordinates && hasImageDimensions
    ? mapOcrBoxToPercent(blockBox(block), Number(imageWidth), Number(imageHeight)) : null)
  const locatedCount = usableBoxes.filter(Boolean).length

  useEffect(() => {
    let active = true
    setPdf(undefined); pdfRef.current = undefined; setPageSize({ width: 0, height: 0 })
    setError(''); setLoading(true); setSelectedBlock(undefined)
    const loadingTask = pdfjsLib.getDocument({ url: sourceUrl, withCredentials: true })
    loadingTask.promise.then(value => {
      if (!active) { void value.destroy(); return }
      pdfRef.current = value
      setPdf(value)
    }).catch(() => {
      if (active) { setError('原件 PDF 加载失败，当前无法显示页面；可使用上方“打开原件对照”查看。'); setLoading(false) }
    })
    return () => {
      active = false
      taskRef.current?.cancel()
      void loadingTask.destroy()
    }
  }, [sourceUrl])

  useEffect(() => {
    const element = stageRef.current
    if (!element) return
    const observer = new ResizeObserver(entries => setStageWidth(entries[0]?.contentRect.width || 0))
    observer.observe(element)
    setStageWidth(element.clientWidth)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    let active = true
    const sequence = ++sequenceRef.current
    taskRef.current?.cancel()
    if (!pdf || !stageWidth) return () => { active = false }
    if (!Number.isInteger(page.page) || !page.page || page.page < 1 || page.page > pdf.numPages) {
      setError('解析单元没有有效的原件页码，无法定位到 PDF 页面。'); setLoading(false)
      return () => { active = false }
    }
    setLoading(true); setError('')
    void pdf.getPage(page.page).then(async pdfPage => {
      if (!active || sequence !== sequenceRef.current) return
      const base = pdfPage.getViewport({ scale: 1 })
      const scale = Math.min(1.5, (stageWidth - 24) / base.width)
      if (!Number.isFinite(scale) || scale <= 0) throw new Error('invalid viewport')
      const viewport = pdfPage.getViewport({ scale })
      const canvas = canvasRef.current
      const context = canvas?.getContext('2d')
      if (!canvas || !context) throw new Error('canvas unavailable')
      const dpr = window.devicePixelRatio || 1
      const width = Math.round(viewport.width); const height = Math.round(viewport.height)
      canvas.width = Math.round(viewport.width * dpr); canvas.height = Math.round(viewport.height * dpr)
      canvas.style.width = `${width}px`; canvas.style.height = `${height}px`
      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      setPageSize({ width, height })
      const task = pdfPage.render({ canvasContext: context, viewport })
      taskRef.current = task
      try { await task.promise }
      catch (cause) { if ((cause as { name?: string })?.name !== 'RenderingCancelledException') throw cause }
      finally { if (sequence === sequenceRef.current) taskRef.current = undefined }
      if (active && sequence === sequenceRef.current) setLoading(false)
    }).catch(() => {
      if (active && sequence === sequenceRef.current) { setError('原件页无法渲染，不能可靠定位；请打开原件核对。'); setLoading(false) }
    })
    return () => { active = false; taskRef.current?.cancel() }
  }, [pdf, page.page, stageWidth])

  const coordinateNotice = invalidBlockCount === rawBlocks?.length && invalidBlockCount > 0
    ? `${invalidBlockCount} 个 OCR 坐标块格式无效，无法定位。`
    : !blocks.length
    ? '本页没有保存 OCR 文字坐标，无法逐块定位；可查看整页原件与右侧完整解析文本进行人工核对。'
    : !hasPixelCoordinates
      ? `坐标系未确认（${extraction?.ocr_coordinate_space || '未记录'}），无法映射到 PDF；不会绘制位置框。`
      : !hasImageDimensions
      ? '已保存 OCR 坐标，但没有保存坐标对应的提交图像尺寸，无法可靠定位；不会猜测或绘制位置框。'
        : locatedCount < blocks.length || invalidBlockCount > 0
        ? `${blocks.length - locatedCount + invalidBlockCount} 个 OCR 坐标块格式无效、缺失或超出图像范围，无法定位；仅显示通过校验的位置框。`
        : ''

  return <div className="ocr-page-comparison">
    <section className="ocr-page-pane" aria-label="原始 PDF 页面">
      <div className="ocr-pane-heading"><b>原始 PDF</b><Tag>第 {page.page || '未知'} 页</Tag></div>
      <div className="ocr-pdf-stage" ref={stageRef}>
        {error && <Alert type="error" showIcon message={error} />}
        {loading && <p role="status">正在显示原件页面…</p>}
        <div className="ocr-pdf-page" style={{ width: pageSize.width, height: pageSize.height }}>
          <canvas ref={canvasRef} aria-label={`原件 PDF 第 ${page.page || '未知'} 页`} />
          {pageSize.width > 0 && hasImageDimensions && blocks.map((block, index) => {
            const box = usableBoxes[index]
            if (!box) return null
            return <button key={index} type="button" className={`ocr-hitbox${selectedBlock === index ? ' selected' : ''}`}
              style={box} aria-label={`定位 OCR 文字块 ${index + 1}`} aria-pressed={selectedBlock === index}
              title={blockText(block)} onClick={() => setSelectedBlock(index)} />
          })}
        </div>
      </div>
      {coordinateNotice && <Alert className="ocr-coordinate-notice" type="warning" showIcon message="无法定位部分或全部识别文字" description={coordinateNotice} />}
      {locatedCount > 0 && <p className="ocr-box-count">已校验坐标 {locatedCount} / {blocks.length} 个。框仅表示 OCR 返回的位置，不代表识别内容正确。</p>}
    </section>
    <section className="ocr-page-pane" aria-label="解析结果">
      <div className="ocr-pane-heading"><b>解析文本</b><Tag>{extraction?.method || '解析方式未记录'}</Tag></div>
      <pre className="original-text">{page.text || '（本单元未识别到文字，请对照原件确认）'}</pre>
      {blocks.length > 0 && <>
        <p className="ocr-block-label">OCR 文字块（选择一项可在原件上定位）</p>
        <div className="ocr-block-list" aria-label="OCR 文字块列表">
          {blocks.map((block, index) => <button key={index} type="button" disabled={!usableBoxes[index]}
            className={`ocr-block-row${selectedBlock === index ? ' selected' : ''}`} aria-pressed={selectedBlock === index}
            onClick={() => setSelectedBlock(index)}>
            <span className="ocr-block-index">{index + 1}</span><span>{blockText(block)}</span>
          </button>)}
        </div>
      </>}
    </section>
  </div>
}
