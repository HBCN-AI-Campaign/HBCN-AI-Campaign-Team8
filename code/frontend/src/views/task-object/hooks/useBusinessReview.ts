import { useCallback, useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { api } from '@/api'
import type { BusinessReviewRun, ExecutionInfo } from '@/types'

/** One task-page snapshot for the summary, review panel and supplement version. */
export function useBusinessReview(code: string, autoLoad = true) {
  const [state, setState] = useState<{
    code: string; review: BusinessReviewRun | null; loading: boolean; error: boolean; progressError?: boolean
  }>({ code, review: null, loading: true, error: false })
  const currentCode = useRef(code)
  currentCode.current = code
  const version = useRef(0)
  const pollingCode = useRef<string | null>(null)
  const pending = useRef<{ code: string; promise: Promise<BusinessReviewRun> } | null>(null)

  const applyReview = useCallback((review: BusinessReviewRun) => {
    if (currentCode.current !== code) return
    version.current += 1
    // A mutation response supersedes reads started before that mutation.
    pending.current = null
    pollingCode.current = review.execution?.recovery_pending === true || ['queued', 'running'].includes(review.execution?.status ?? '') ? code : null
    setState({ code, review, loading: false, error: false })
  }, [code])

  const load = useCallback(async (silent = false, afterChange = false, acceptedExecution?: ExecutionInfo | null): Promise<BusinessReviewRun | null> => {
    if (currentCode.current !== code) return null
    const requestVersion = ++version.current
    if (afterChange) {
      pending.current = null
      pollingCode.current = acceptedExecution?.recovery_pending === true || ['queued', 'running'].includes(acceptedExecution?.status ?? '') ? code : null
    }
    if (!silent) setState(previous => ({ code,
      review: previous.code === code && !afterChange ? previous.review : null,
      loading: true, error: false }))
    const request = pending.current?.code === code ? pending.current
      : { code, promise: api.businessReview(code, { silent }) }
    pending.current = request
    try {
      const review = await request.promise
      if (requestVersion !== version.current || currentCode.current !== code) return null
      pollingCode.current = review.execution?.recovery_pending === true || ['queued', 'running'].includes(review.execution?.status ?? '') ? code : null
      setState({ code, review, loading: false, error: false })
      return review
    } catch (error) {
      if (requestVersion === version.current && currentCode.current === code) {
        const status = axios.isAxiosError(error) ? error.response?.status : undefined
        if (status != null && status >= 400 && status < 500 && ![408, 429].includes(status)) {
          pollingCode.current = null
        }
        setState({ code, review: null, loading: false, error: true })
      }
      return null
    } finally {
      if (pending.current === request) pending.current = null
    }
  }, [code])

  useEffect(() => {
    if (autoLoad) void load()
    return () => { version.current += 1 }
  }, [load, autoLoad])

  const review = state.code === code ? state.review : null
  const loading = state.code !== code || state.loading
  const error = state.code === code && state.error
  const pollProgress = useCallback(async () => {
    // A failed full read may have cleared the snapshot while execution was
    // active. Recover that snapshot instead of dropping the polling chain.
    if (!review) { await load(true); return }
    // Older servers can still be used while the local backend is reloading.
    if (typeof api.executionProgress !== 'function') { await load(true); return }
    const requestVersion = ++version.current
    try {
      const execution = await api.executionProgress(code)
      if (currentCode.current !== code || requestVersion !== version.current) return
      if (!execution || (execution.recovery_pending !== true && !['queued', 'running'].includes(execution.status))) {
        // Publish conclusions only after fetching the final committed review.
        await load(true)
        return
      }
      setState(previous => previous.code !== code || !previous.review ? previous : {
        ...previous, review: { ...previous.review, execution }, progressError: false,
      })
    } catch (failure) {
      if (currentCode.current !== code || requestVersion !== version.current) return
      const status = axios.isAxiosError(failure) ? failure.response?.status : undefined
      if (status === 404) { await load(true); return }
      if (status != null && status >= 400 && status < 500 && ![408, 429].includes(status)) pollingCode.current = null
      // Keep the last actual progress and results during transient read failures.
      setState(previous => ({ ...previous, progressError: true }))
    }
  }, [code, load, review])
  useEffect(() => {
    // Remember only whether a real execution was active, never a valid conclusion.
    // Every settled read updates state so another failed poll also schedules once.
    if (state.code !== code || state.loading || pollingCode.current !== code) return
    const timer = window.setTimeout(() => void pollProgress(), 1500)
    return () => window.clearTimeout(timer)
  }, [state, code, pollProgress])

  return { review, loading, error, load, applyReview, progressError: state.code === code && !!state.progressError }
}
