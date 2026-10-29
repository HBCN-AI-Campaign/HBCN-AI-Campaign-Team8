import { useCallback, useEffect, useRef, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '@/api'
import type { SupplementDocumentInput, SupplementFieldUpdate, TaskDetail } from '@/types'

/**
 * 补件流程（经办人）：字段回填 + 追加文件 + 提交。
 */
export function useSupplement(
  code: string,
  onDetailRefresh: (d: TaskDetail) => void,
  message: MessageInstance,
  onSubmitted?: () => void,
  currentInputDigest = '',
) {
  const [supping, setSupping] = useState(false)
  const [suppNote, setSuppNote] = useState('')
  // doc_code → { field_key → new value }
  const [suppEdits, setSuppEdits] = useState<Record<string, Record<string, string>>>({})
  const [suppDocuments, setSuppDocuments] = useState<SupplementDocumentInput[]>([])
  const [parsing, setParsing] = useState(false)
  const [inputDigest, setInputDigest] = useState('')
  const generation = useRef(0)
  const submitting = useRef(false)
  const submitted = useRef(onSubmitted); submitted.current = onSubmitted
  useEffect(() => {
    generation.current += 1
    submitting.current = false
    setSuppEdits({}); setSuppDocuments([]); setSuppNote(''); setInputDigest(''); setSupping(false); setParsing(false)
    return () => { generation.current++ }
  }, [code])
  // Bind the draft once; polling must not silently rebase edits onto new materials.
  useEffect(() => {
    if (!inputDigest && currentInputDigest) setInputDigest(currentInputDigest)
  }, [inputDigest, currentInputDigest])

  // 取字段当前显示值：优先改过的，否则原值
  const fieldVal = useCallback(
    (docCode: string, key: string, original: unknown): string => {
      const e = suppEdits[docCode]
      if (e && key in e) return e[key]
      if (original == null) return ''
      return Array.isArray(original) ? original.join('，') : String(original)
    },
    [suppEdits],
  )

  const setField = useCallback((docCode: string, key: string, v: string) => {
    setSuppEdits((prev) => ({
      ...prev,
      [docCode]: { ...(prev[docCode] || {}), [key]: v },
    }))
  }, [])

  const doSupplement = useCallback(async (documents?: SupplementDocumentInput[]) => {
    if (submitting.current) return
    // 扁平化字段改动
    const field_updates: SupplementFieldUpdate[] = []
    for (const [doc_code, fields] of Object.entries(suppEdits)) {
      for (const [field_key, value] of Object.entries(fields)) {
        field_updates.push({ doc_code, field_key, value })
      }
    }
    if (!inputDigest || parsing && !documents) { message.info('请等待材料版本读取及文件识别完成'); return }
    const current = generation.current
    submitting.current = true
    setSupping(true)
    try {
      await api.supplementTask(code, {
        note: suppNote,
        field_updates,
        input_digest: inputDigest,
        documents: documents ?? suppDocuments,
      })
      if (current !== generation.current) return
      // 刷新详情
      const fresh = await api.taskDetail(code)
      if (current !== generation.current) return
      onDetailRefresh(fresh)
      setSuppEdits({})
      setSuppDocuments([])
      setSuppNote('')
      setInputDigest('')
      message.success('补件已提交，已读取最新任务；请查看字段和审核结果')
      submitted.current?.()
    } catch {
      // 写入可能已完成；只读取快照，保留草稿与提交时的版本，不重试写请求。
      try {
        const fresh = await api.taskDetail(code)
        if (current !== generation.current) return
        onDetailRefresh(fresh)
      } catch { /* 拦截器已提示读取失败 */ }
      if (current === generation.current) message.warning('补件响应未确认，已尝试读取最新结果；未重复提交，补件草稿已保留。')
    } finally {
      if (current === generation.current) { submitting.current = false; setSupping(false) }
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
