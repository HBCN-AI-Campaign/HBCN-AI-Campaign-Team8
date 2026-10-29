import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'

/** One task-page snapshot for the summary, review panel and supplement version. */
export function useBusinessReview(code: string) {
  const [state, setState] = useState<{
    code: string; review: BusinessReviewRun | null; loading: boolean; error: boolean
  }>({ code, review: null, loading: true, error: false })
  const currentCode = useRef(code)
  currentCode.current = code
  const version = useRef(0)
  const pending = useRef<{ code: string; promise: Promise<BusinessReviewRun> } | null>(null)

  const applyReview = useCallback((review: BusinessReviewRun) => {
    if (currentCode.current !== code) return
    version.current += 1
    // A mutation response supersedes reads started before that mutation.
    pending.current = null
    setState({ code, review, loading: false, error: false })
  }, [code])

  const load = useCallback(async (silent = false, afterChange = false): Promise<BusinessReviewRun | null> => {
    if (currentCode.current !== code) return null
    const requestVersion = ++version.current
    if (afterChange) pending.current = null
    if (!silent) setState(previous => ({ code,
      review: previous.code === code && !afterChange ? previous.review : null,
      loading: true, error: false }))
    const request = pending.current?.code === code ? pending.current
      : { code, promise: api.businessReview(code) }
    pending.current = request
    try {
      const review = await request.promise
      if (requestVersion !== version.current || currentCode.current !== code) return null
      setState({ code, review, loading: false, error: false })
      return review
    } catch {
      if (requestVersion === version.current && currentCode.current === code) {
        setState({ code, review: null, loading: false, error: true })
      }
      return null
    } finally {
      if (pending.current === request) pending.current = null
    }
  }, [code])

  useEffect(() => {
    void load()
    return () => { version.current += 1 }
  }, [load])

  const review = state.code === code ? state.review : null
  const loading = state.code !== code || state.loading
  const error = state.code === code && state.error
  useEffect(() => {
    if (loading || error || !['queued', 'running'].includes(review?.execution?.status ?? '')) return
    const timer = window.setTimeout(() => void load(true), 1500)
    return () => window.clearTimeout(timer)
  }, [review, loading, error, load])

  return { review, loading, error, load, applyReview }
}
