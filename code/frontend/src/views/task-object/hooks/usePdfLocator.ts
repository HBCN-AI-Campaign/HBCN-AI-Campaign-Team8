import { useCallback, useEffect, useMemo, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import type { DocumentOut, FieldSource, TaskDetail } from '@/types'
import type { ViewerDocument } from '@/components/PdfSourceViewer'
import { typeLabel } from '@/utils'

type PdfMode = 'locate' | 'browse'

/**
 * PDF 定位：封装 PdfSourceViewer 的 visible/source/mode 状态，
 * 以及入口 viewDoc（整份浏览）/ locateRow / locateDocField（定位高亮）/
 * browseDocument / selectDocument（跨单据翻阅）。
 */
export function usePdfLocator(
  detail: TaskDetail | null,
  message: MessageInstance,
  scopeKey?: string,
) {
  const [pdfVisible, setPdfVisible] = useState(false)
  const [pdfSource, setPdfSource] = useState<FieldSource | null>(null)
  const [pdfMode, setPdfMode] = useState<PdfMode>('locate')
  useEffect(() => {
    setPdfVisible(false)
    setPdfSource(null)
    setPdfMode('locate')
  }, [detail?.task_code, scopeKey])

  const openWith = useCallback((src: FieldSource, mode: PdfMode) => {
    setPdfSource(src)
    setPdfMode(mode)
    setPdfVisible(true)
  }, [])

  const pdfDocuments = useMemo<ViewerDocument[]>(
    () => (detail?.documents ?? []).map((doc) => ({
      doc_code: doc.doc_code,
      pdf_file: doc.pdf_file ?? null,
      label: typeLabel(doc.type_code),
    })),
    [detail],
  )

  const close = useCallback(() => setPdfVisible(false), [])

  // 点击已归集单据标签 / 结果表「查看」—— 打开整份 PDF（浏览模式，无高亮）
  const viewDoc = useCallback(
    (docId: number) => {
      const d: DocumentOut | undefined = detail?.documents.find((x) => x.id === docId)
      if (!d?.pdf_file) {
        message.info('该单据无原件 PDF')
        return
      }
      openWith({
        doc_code: d.doc_code,
        type_code: d.type_code,
        pdf_file: d.pdf_file,
        page: 1,
        bbox: [],
      }, 'browse')
    },
    [detail, message, openWith],
  )

  // 规则明细表「定位原文」—— 直接用行里的 source（含 bbox 高亮）
  const locateRow = useCallback(
    (source?: FieldSource | null) => {
      if (!source?.pdf_file) {
        message.info('该项暂无可定位的原文')
        return
      }
      openWith(source, 'locate')
    },
    [message, openWith],
  )

  // 预留：按单据字段键定位（Vue 版亦为预留，未接 UI）
  const locateDocField = useCallback(
    (docId: number, fieldKey: string) => {
      const d = detail?.documents.find((x) => x.id === docId)
      const src = d?.field_sources?.[fieldKey]
      if (!d?.pdf_file || !src?.bbox) {
        message.info('该字段暂无可定位的原文')
        return
      }
      openWith({
        doc_code: d.doc_code,
        type_code: d.type_code,
        pdf_file: d.pdf_file,
        page: src.page,
        bbox: src.bbox,
      }, 'locate')
    },
    [detail, message, openWith],
  )

  // 按单据号浏览整份原件（整卷翻阅，无高亮）
  const browseDocument = useCallback(
    (docCode: string) => {
      const d = detail?.documents.find((x) => x.doc_code === docCode)
      if (!d?.pdf_file) {
        message.info('该单据无原件 PDF')
        return
      }
      setPdfMode('browse')
      setPdfSource({
        doc_code: d.doc_code,
        type_code: d.type_code,
        pdf_file: d.pdf_file,
        page: 1,
        bbox: [],
      })
      setPdfVisible(true)
    },
    [detail, message],
  )

  // 模态内切换单据：保持打开与当前模式，仅换原件；已有该单据的来源则沿用其定位
  const selectDocument = useCallback(
    (index: number) => {
      const d = detail?.documents[index]
      if (!d?.pdf_file) return
      setPdfSource((prev) => prev && prev.doc_code === d.doc_code
        ? prev
        : {
            doc_code: d.doc_code,
            type_code: d.type_code,
            pdf_file: d.pdf_file,
            page: 1,
            bbox: [],
          })
      setPdfVisible(true)
    },
    [detail],
  )

  return {
    pdfVisible,
    pdfSource,
    pdfMode,
    pdfDocuments,
    viewDoc,
    locateRow,
    locateDocField,
    browseDocument,
    selectDocument,
    close,
  }
}
