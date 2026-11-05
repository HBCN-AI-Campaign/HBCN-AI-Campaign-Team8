import { useCallback, useEffect, useRef, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '@/api'
import type { SupplementDocumentInput, SupplementFieldUpdate, TaskDetail, TaskOut } from '@/types'

/**
 * 补件流程（经办人）：字段回填 + 追加文件 + 提交。
 */
export function useSupplement(
  code: string,
  onDetailRefresh: (d: TaskDetail, supplemented?: boolean) => void,
  message: MessageInstance,
  onSubmitted?: (task: TaskOut, hasMaterialChanges: boolean) => void,
  currentInputDigest = '',
) {
  const [supping, setSupping] = useState(false)
  const [suppNote, setSuppNote] = useState('')
  // doc_code → { field_key → new value }
  const [suppEdits, setSuppEdits] = useState<Record<string, Record<string, string | boolean>>>({})
  const [suppDocuments, setSuppDocuments] = useState<SupplementDocumentInput[]>([])
  const [parsing, setParsing] = useState(false)
  const [inputDigest, setInputDigest] = useState('')
  const generation = useRef(0)
  const currentCode = useRef(code); currentCode.current = code
  const consumedDigest = useRef('')
  const submitting = useRef(false)
  const submitted = useRef(onSubmitted); submitted.current = onSubmitted
  useEffect(() => {
    generation.current += 1
    consumedDigest.current = ''
    submitting.current = false
    setSuppEdits({}); setSuppDocuments([]); setSuppNote(''); setInputDigest(''); setSupping(false); setParsing(false)
    return () => { generation.current++ }
  }, [code])
  // Bind the draft once; polling must not silently rebase edits onto new materials.
  useEffect(() => {
    if (!inputDigest && currentInputDigest && currentInputDigest !== consumedDigest.current) {
      setInputDigest(currentInputDigest)
    }
  }, [inputDigest, currentInputDigest])

  // 取字段当前显示值：优先改过的，否则原值
  const fieldVal = useCallback(
    (docCode: string, key: string, original: unknown): string => {
      const e = suppEdits[docCode]
      if (e && key in e) return String(e[key])
      if (original == null) return ''
      return Array.isArray(original) ? original.join('，') : String(original)
    },
    [suppEdits],
  )

  const setField = useCallback((docCode: string, key: string, v: string | boolean) => {
    setSuppEdits((prev) => ({
      ...prev,
      [docCode]: { ...(prev[docCode] || {}), [key]: v },
    }))
  }, [])

  const doSupplement = useCallback(async (documents?: SupplementDocumentInput[]) => {
    if (submitting.current || currentCode.current !== code) return
    // 扁平化字段改动
    const field_updates: SupplementFieldUpdate[] = []
    for (const [doc_code, fields] of Object.entries(suppEdits)) {
      for (const [field_key, value] of Object.entries(fields)) {
        field_updates.push({ doc_code, field_key, value })
      }
    }
    if (!inputDigest || parsing) { message.info('请等待材料版本读取及文件识别完成'); return }
    const current = generation.current
    const submittedDocuments = documents ?? suppDocuments
    const hasMaterialChanges = field_updates.length > 0 || submittedDocuments.length > 0
    submitting.current = true
    setSupping(true)
    let accepted = false
    try {
      const receipt = await api.supplementTask(code, {
        note: suppNote,
        field_updates,
        input_digest: inputDigest,
        documents: submittedDocuments,
      })
      if (current !== generation.current || currentCode.current !== code) return
      accepted = true
      // A positive write receipt is authoritative even if the following GET fails.
      consumedDigest.current = inputDigest
      setSuppEdits({})
      setSuppDocuments([])
      setSuppNote('')
      setInputDigest('')
      message.success(['queued', 'running'].includes(receipt.execution?.status ?? '')
        ? '补充内容已保存，审核正在后台处理'
        : '补充内容已保存，请查看当前审核结果')
      submitted.current?.(receipt, hasMaterialChanges)
      const fresh = await api.taskDetail(code)
      if (current !== generation.current || currentCode.current !== code) return
      onDetailRefresh(fresh, true)
    } catch {
      if (current !== generation.current || currentCode.current !== code) return
      if (accepted) {
        message.warning('补件已保存，详情暂未刷新；请刷新任务查看，勿重复提交。')
        return
      }
      // 写入可能已完成；只读取快照，保留草稿与提交时的版本，不重试写请求。
      try {
        const fresh = await api.taskDetail(code)
        if (current !== generation.current || currentCode.current !== code) return
        onDetailRefresh(fresh, false)
      } catch { /* 拦截器已提示读取失败 */ }
      if (current === generation.current && currentCode.current === code) message.warning('补件响应未确认，已尝试读取最新结果；未重复提交，补件草稿已保留。')
    } finally {
      if (current === generation.current && currentCode.current === code) { submitting.current = false; setSupping(false) }
    }
  }, [code, suppEdits, suppDocuments, suppNote, inputDigest, parsing, onDetailRefresh, message])

  return {
    supping,
    suppNote,
    setSuppNote,
    suppEdits,
    suppDocuments,
    setSuppDocuments,
    parsing,
    setParsing,
    inputDigest,
    fieldVal,
    setField,
    doSupplement,
  }
}
