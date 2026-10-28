import { useCallback, useRef, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import type { UploadFile } from 'antd/es/upload/interface'
import { api } from '@/api'
import type { ParseResult, SupplementDocumentInput, TaskDetail } from '@/types'

/**
 * 补件流程（经办人）：上传补件文件 → 流式识别（带进度）→ 提交解析结果，
 * 后端据回执入库并对整任务重核。文字识别进度与「发起审核任务」一致。
 */
export function useSupplement(
  code: string,
  onDetailRefresh: (d: TaskDetail, supplemented?: boolean) => void,
  message: MessageInstance,
) {
  const [supping, setSupping] = useState(false)
  const [suppNote, setSuppNote] = useState('')
  const [suppFiles, setSuppFiles] = useState<File[]>([])
  const [suppFileList, setSuppFileList] = useState<UploadFile[]>([])
  // 识别进度（流式，与创建任务一致）
  const [parsing, setParsing] = useState(false)
  const [parseProgress, setParseProgress] = useState('')
  const [parseRunId, setParseRunId] = useState('')
  const [parsed, setParsed] = useState<ParseResult | null>(null)
  const generation = useRef(0)

  const onSuppUploadChange = useCallback((info: { fileList: UploadFile[] }) => {
    // 文件集变化即作废上一次识别结果，必须重新识别后才能提交
    generation.current++
    setSuppFileList(info.fileList)
    setSuppFiles(info.fileList.map((file) => file.originFileObj as File).filter(Boolean))
    setParsed(null)
    setParseProgress('')
    setParseRunId('')
  }, [])

  // 识别补件材料（startParseRun + 轮询进度，文字识别过程可见）
  const parseSupplement = useCallback(async (): Promise<ParseResult | null> => {
    if (!suppFiles.length) {
      message.info('请先选择补件文件')
      return null
    }
    const current = ++generation.current
    setParsing(true)
    setParsed(null)
    setParseProgress('')
    setParseRunId('')
    try {
      const result = await api.parseFiles(
        suppFiles,
        (text) => { if (current === generation.current) setParseProgress(text) },
        (runId) => { if (current === generation.current) setParseRunId(runId) },
      )
      if (current !== generation.current) return null
      if (!result.parse_run_id || !result.documents.length || result.documents.some((d) => d.type_code === 'UNKNOWN')) {
        message.error('存在尚未完成识别的文件，请核实文件内容后重新识别')
        return null
      }
      setParsed(result)
      return result
    } catch {
      if (current === generation.current) message.error('补件文件识别未完成，请检查后重试；本次补件尚未提交')
      return null
    } finally {
      if (current === generation.current) setParsing(false)
    }
  }, [suppFiles, message])

  const doSupplement = useCallback(async () => {
    if (!suppFiles.length) {
      message.info('请先上传补件文件')
      return
    }
    if (parsing || supping) {
      return
    }
    let readyParsed = parsed
    if (!readyParsed?.parse_run_id) {
      readyParsed = await parseSupplement()
    }
    if (!readyParsed?.parse_run_id) {
      return
    }
    const documents: SupplementDocumentInput[] = readyParsed.documents.map((d) => ({
      doc_code: d.doc_code,
      type_code: d.type_code,
      parse_run_id: readyParsed.parse_run_id,
      fields: Object.fromEntries(d.fields.map((f) => [f.key, f.value])),
      pdf_file: d.pdf_file ?? null,
      field_sources: Object.fromEntries(
        d.fields.filter((f) => f.source).map((f) => [f.key, f.source!]),
      ),
    }))
    const current = generation.current
    setSupping(true)
    try {
      await api.supplementTask(code, { note: suppNote, documents })
      // 刷新详情
      const fresh = await api.taskDetail(code)
      if (current !== generation.current) return
      onDetailRefresh(fresh, true)
      setSuppFiles([])
      setSuppFileList([])
      setSuppNote('')
      setParsed(null)
      setParseProgress('')
      setParseRunId('')
      message.success('补件文件已提交并完成重新核对，任务已转回审核人处理')
    } catch {
      // 写入可能已完成；只读取快照，保留草稿，不重试写请求。
      try {
        const fresh = await api.taskDetail(code)
        if (current !== generation.current) return
        onDetailRefresh(fresh, false)
      } catch { /* 拦截器已提示读取失败 */ }
      if (current === generation.current) message.warning('补件响应未确认，已尝试读取最新结果；未重复提交，补件草稿已保留。')
    } finally {
      if (current === generation.current) setSupping(false)
    }
  }, [code, suppFiles, suppNote, parsing, supping, parsed, parseSupplement, onDetailRefresh, message])

  return {
    supping,
    suppNote,
    setSuppNote,
    suppFiles,
    suppFileList,
    onSuppUploadChange,
    parsing,
    parseProgress,
    parseRunId,
    parsed,
    parseSupplement,
    doSupplement,
  }
}
