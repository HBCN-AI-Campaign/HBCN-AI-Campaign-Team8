import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '@/api'
import type { ReviewEvent, ReviewSummary } from '@/types'

export type ResolveKind = 'accept' | 'keep' | 'ack'

/**
 * 智能审核会话：点「开始智能处理」→ 调后端 `/ai/start`，由后端调用对方外部智能
 * 审核服务（只传 task_code）产出需处理项（风险 / 人工处理 / 执行失败事件），
 * 落库后返回。审核人可在页面逐项处置（accept/keep/ack）。
 *
 * 已移除旧版的关联归集树动画与 Agent 思考流播放占位。
 */
export function useAiSession(
  code: string,
  onResultsRefresh: () => void | Promise<void>,
  onStatusChange?: (status: string) => void,
  onSummaryGenerated?: (summary: ReviewSummary) => void,
  initialStarted = false,
) {
  const [events, setEvents] = useState<ReviewEvent[]>([])
  const [counts, setCounts] = useState<Record<string, number>>({})
  const [aiRunning, setAiRunning] = useState(false)
  const [started, setStarted] = useState(initialStarted)

  const [resolved, setResolved] = useState<Record<string, ResolveKind>>({})
  const [pendComment, setPendComment] = useState<Record<string, string>>({})
  const resolvedRef = useRef<Record<string, ResolveKind>>({})

  const resetAi = useCallback(() => {
    setEvents([])
    setCounts({})
    setResolved({})
    setPendComment({})
    resolvedRef.current = {}
  }, [])

  useEffect(() => {
    if (initialStarted) setStarted(true)
  }, [initialStarted])

  const applySession = useCallback((session: { events: ReviewEvent[]; counts?: Record<string, number> }) => {
    setEvents(session.events)
    setCounts(session.counts || {})
    const done: Record<string, ResolveKind> = {}
    for (const event of session.events) {
      if (event.status === 'accept' || event.status === 'keep' || event.status === 'ack') {
        done[event.id] = event.status
      }
    }
    setResolved(done)
    resolvedRef.current = done
  }, [])

  useEffect(() => {
    if (!initialStarted || events.length > 0 || aiRunning) return
    let disposed = false
    void api.aiSession(code).then((session) => {
      if (!disposed) applySession(session)
    }).catch(() => {
      /* 拦截器已提示 */
    })
    return () => {
      disposed = true
    }
  }, [initialStarted, events.length, aiRunning, code, applySession])

  const aiStart = useCallback(async () => {
    if (aiRunning) return
    resetAi()
    setAiRunning(true)
    try {
      // 启动即进入「智能审核中」
      onStatusChange?.('ai_reviewing')
      const session = await api.aiStart(code)
      applySession(session)
      if (session.summary) onSummaryGenerated?.(session.summary)
      setStarted(true)

      await onResultsRefresh()

      // 需处理项已产出 → 任务进入「待复核」
      try {
        const t = await api.aiComplete(code)
        onStatusChange?.(t.status)
      } catch {
        /* 状态由后端兜底 */
      }
    } catch {
      /* 拦截器已提示 */
    } finally {
      setAiRunning(false)
    }
  }, [aiRunning, code, resetAi, onResultsRefresh, onStatusChange, onSummaryGenerated, applySession])

  const aiRestart = useCallback(() => {
    void aiStart()
  }, [aiStart])

  const resolve = useCallback(
    async (p: ReviewEvent, kind: ResolveKind) => {
      try {
        const out = await api.aiResolve(code, p.id, kind, pendComment[p.id] || '')
        setResolved((prev) => {
          const next = { ...prev, [p.id]: kind }
          resolvedRef.current = next
          return next
        })
        setCounts(out.counts || {})
        await onResultsRefresh()
      } catch {
        /* 拦截器已提示 */
      }
    },
    [code, pendComment, onResultsRefresh],
  )

  const openEvents = useMemo(
    () => events.filter((e) => !resolved[e.id]),
    [events, resolved],
  )

  const ackAll = useCallback(async () => {
    for (const e of openEvents) {
      // eslint-disable-next-line no-await-in-loop
      await resolve(e, 'ack')
    }
  }, [openEvents, resolve])

  const setPendCommentFor = useCallback((id: string, v: string) => {
    setPendComment((prev) => ({ ...prev, [id]: v }))
  }, [])

  const resolvedLabel = useCallback(
    (id: string) => {
      const k = resolved[id]
      if (k === 'accept') return '✓ 已确认 · 判定无实质影响'
      if (k === 'keep') return '■ 已保留异常 · 待进一步处理'
      return '✓ 已知悉 · 记录在案'
    },
    [resolved],
  )

  return {
    // state
    events,
    counts,
    aiRunning,
    started,
    resolved,
    pendComment,
    openEvents,
    // actions
    aiStart,
    aiRestart,
    resolve,
    ackAll,
    setPendCommentFor,
    resolvedLabel,
  }
}
