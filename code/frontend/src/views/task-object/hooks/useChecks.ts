import { useCallback, useEffect, useMemo, useRef, useState, type SetStateAction } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '@/api'
import type { CheckResult, FieldSource, TaskDetail } from '@/types'
import { documentUrl } from '@/utils'
import { useAuthStore } from '@/stores/auth'

export type RowData = {
  key: number
  label: string
  value: string
  flag: string
  source: FieldSource | null
}

// 规则明细行：[label, value, flag, source?] → 结构化
export function toRows(detail: (string | FieldSource | null)[][]): RowData[] {
  return detail.map((row, i) => ({
    key: i,
    label: String(row[0] ?? ''),
    value: String(row[1] ?? ''),
    flag: String(row[2] ?? ''),
    source: (row[3] as FieldSource) || null,
  }))
}

/** Task reads, original downloads and the existing task commands. */
export function useChecks(code: string, message: MessageInstance) {
  const [detail, setDetailState] = useState<TaskDetail | null>(null)
  const [results, setResults] = useState<CheckResult[]>([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState(false)
  const [resultsError, setResultsError] = useState(false)
  const pendingRead = useRef<{
    code: string; detail: Promise<TaskDetail>; results: Promise<CheckResult[]>; onSettled?: () => void
  } | null>(null)
  const loadVersion = useRef(0)
  const generation = useRef(0)
  const resultVersion = useRef(0)
  const command = useRef<symbol | null>(null)
  const currentCode = useRef(code)
  currentCode.current = code
  // A write receipt supersedes reads started before it, even within one task.
  const setDetail = useCallback((next: SetStateAction<TaskDetail | null>) => {
    if (currentCode.current !== code) return
    loadVersion.current += 1
    resultVersion.current += 1
    pendingRead.current = null
    setLoading(false)
    setLoadError(false)
    setDetailState(next)
  }, [code])
  // A background refresh may apply only until a newer write or page read starts.
  const captureDetailRefresh = useCallback(() => {
    const version = loadVersion.current
    const current = generation.current
    return (fresh: TaskDetail): boolean => {
      if (currentCode.current !== code || current !== generation.current || version !== loadVersion.current) return false
      setDetail(fresh)
      return true
    }
  }, [code, setDetail])
  const [running, setRunning] = useState(false)
  const [acting, setActing] = useState(false)

  const counts = useMemo(() => {
    const c: Record<string, number> = { pass: 0, fail: 0, warn: 0 }
    for (const r of results) c[r.status] = (c[r.status] || 0) + 1
    return c
  }, [results])

  const flagged = useMemo(() => results.filter((r) => r.status !== 'pass'), [results])

  const attachableDocs = useMemo(
    () => (detail?.documents ?? []).filter((d) => !!d.pdf_file),
    [detail],
  )

  const docUrl = useCallback(
    (pf: string) => documentUrl(pf),
    [],
  )

  // 下载 / 新标签页打开某单据原件
  const downloadDoc = useCallback(
    (d: { doc_code: string; pdf_file?: string | null }) => {
      if (!d.pdf_file) {
        message.info('该单据暂无原件 PDF')
        return
      }
      void (async () => {
        try {
          const response = await fetch(documentUrl(d.pdf_file!), {
            headers: { Authorization: `Bearer ${useAuthStore.getState().token}` },
          })
          if (!response.ok) throw new Error(String(response.status))
          const url = URL.createObjectURL(await response.blob())
          const a = document.createElement('a')
          const extension = d.pdf_file!.split('.').pop()?.toLowerCase()
          a.href = url
          a.download = `${d.doc_code}.${extension && ['pdf', 'png', 'jpg', 'jpeg', 'webp'].includes(extension) ? extension : 'pdf'}`
          a.click()
          setTimeout(() => URL.revokeObjectURL(url), 1000)
          message.success('原件已下载，请核对后手动添加到邮件附件')
        } catch { message.error('原件下载失败，请确认访问权限及原件是否存在') }
      })()
    },
    [docUrl, message],
  )

  // 初始化：并行拉取详情 + 结果
  const load = useCallback(async (onSettled?: () => void) => {
    if (currentCode.current !== code) return
    const version = ++loadVersion.current
    const resultsRequest = ++resultVersion.current
    setLoading(true)
    setLoadError(false)
    // StrictMode and overlapping refreshes share reads, never across tasks or writes.
    const request: NonNullable<typeof pendingRead.current> = pendingRead.current?.code === code ? pendingRead.current
      : { code, detail: api.taskDetail(code), results: api.getResults(code) }
    if (onSettled) request.onSettled = onSettled
    pendingRead.current = request
    try {
      const [d, r] = await Promise.allSettled([
        request.detail.then(value => {
          if (version === loadVersion.current && currentCode.current === code) {
            setDetailState(value)
            setLoading(false)
          }
          return value
        }, error => {
          if (version === loadVersion.current && currentCode.current === code) {
            setLoadError(true)
            setLoading(false)
          }
          throw error
        }),
        request.results.then(value => {
          if (version === loadVersion.current && resultsRequest === resultVersion.current && currentCode.current === code) {
            setResults(value)
            setResultsError(false)
          }
          return value
        }, error => {
          if (version === loadVersion.current && resultsRequest === resultVersion.current && currentCode.current === code) {
            setResults([])
            setResultsError(true)
          }
          throw error
        }),
      ])
      if (version !== loadVersion.current || currentCode.current !== code) return
      // Initial page reads continue automatically even if one independent read failed.
      const settled = request.onSettled
      request.onSettled = undefined
      settled?.()
      if (d.status === 'rejected') throw d.reason
      if (r.status === 'rejected') throw r.reason
      return d.value
    } finally {
      if (pendingRead.current === request) pendingRead.current = null
      if (version === loadVersion.current) setLoading(false)
    }
  }, [code])

  useEffect(() => {
    setDetailState(null); setResults([]); setRunning(false); setActing(false); setLoading(false)
    setLoadError(false)
    setResultsError(false)
    command.current = null
    return () => { loadVersion.current += 1; resultVersion.current += 1; generation.current += 1 }
  }, [code])

  const refreshResults = useCallback(async () => {
    if (currentCode.current !== code) return
    pendingRead.current = null
    const current = generation.current
    const version = ++resultVersion.current
    try {
      const r = await api.getResults(code)
      if (current !== generation.current || version !== resultVersion.current) return
      setResults(r)
      setResultsError(false)
      return r
    } catch (error) {
      if (current === generation.current && version === resultVersion.current) {
        setResults([])
        setResultsError(true)
      }
      throw error
    }
  }, [code])

  // 字段被更正后：即时把已展示的规则明细值替换为新值（判定仍需「重新核对」才会重算）
  const patchFieldValue = useCallback(
    (docId: number, fieldKey: string, newValue: string) => {
      setResults((prev) =>
        prev.map((r) => {
          let touched = false
          const detail = (r.detail as (string | FieldSource | null)[][]).map((row) => {
            const src = row[3] as FieldSource | null
            if (src && src.doc_id === docId && src.field_key === fieldKey) {
              touched = true
              return [row[0], newValue, row[2], row[3]]
            }
            return row
          })
          return touched ? { ...r, detail } : r
        }),
      )
    },
    [],
  )

  const run = useCallback(async () => {
    if (command.current || currentCode.current !== code) return
    const operation = Symbol()
    command.current = operation
    const current = generation.current
    setRunning(true)
    try {
      const res = await api.runChecks(code)
      if (current !== generation.current) return
      await load()
      if (current !== generation.current) return
      if (res.execution && res.execution.status !== 'completed') {
        message.info('已读取后台执行状态，请以实际处理结果为准')
      } else message.success(
        `核对完成：${res.counts.pass || 0} 通过 / ${res.counts.fail || 0} 不通过 / ${
          res.counts.warn || 0
        } 提示`,
      )
    } catch {
      /* 拦截器已提示 */
    } finally {
      if (command.current === operation) command.current = null
      if (current === generation.current) setRunning(false)
    }
  }, [code, load, message])

  const doComplete = useCallback(async () => {
    if (currentCode.current !== code) throw new Error('TASK_CHANGED')
    if (command.current) throw new Error('TASK_ACTION_IN_PROGRESS')
    const operation = Symbol()
    command.current = operation
    const current = generation.current
    loadVersion.current += 1
    setActing(true)
    pendingRead.current = null
    try {
      const t = await api.completeTask(code, '')
      if (current !== generation.current) return
      setDetail((prev) => (prev ? { ...prev, ...t } : prev))
      message.success('任务已关闭归档')
    } catch (error) {
      if (current === generation.current) await load().catch(() => {})
      // Modal.confirm keeps its confirmation open when onOk rejects.
      throw error
    } finally {
      if (command.current === operation) command.current = null
      if (current === generation.current) setActing(false)
    }
  }, [code, load, message])

  return {
    detail,
    setDetail,
    captureDetailRefresh,
    results,
    loading,
    loadError,
    resultsError,
    running,
    acting,
    counts,
    flagged,
    attachableDocs,
    docUrl,
    downloadDoc,
    load,
    refreshResults,
    patchFieldValue,
    run,
    doComplete,
  }
}
