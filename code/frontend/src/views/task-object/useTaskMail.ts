import { useCallback, useEffect, useRef, useState } from 'react'
import { taskMailApi } from './taskMailApi'
import type { TaskMailSnapshot } from './taskMailTypes'

export function useTaskMail(code: string, refreshKey: string) {
  const [snapshot, setSnapshot] = useState<TaskMailSnapshot | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const generation = useRef(0)
  const commandBusy = useRef(false)
  const reads = useRef(0)
  useEffect(() => {
    generation.current += 1; commandBusy.current = false; setSnapshot(null); setBusy(false); setError('')
    return () => { generation.current += 1 }
  }, [code])
  const refresh = useCallback(async () => {
    if (commandBusy.current) return
    const current = generation.current, request = ++reads.current
    setLoading(true)
    try {
      const next = await taskMailApi.get(code)
      if (current === generation.current && request === reads.current) { setSnapshot(next); setError('') }
    } catch {
      if (current === generation.current && request === reads.current) setError('正式邮件读取失败，保留已有内容；请刷新重试。')
    } finally {
      if (current === generation.current && request === reads.current) setLoading(false)
    }
  }, [code])
  useEffect(() => { void refresh() }, [refresh, refreshKey])
  const command = async (operation: () => Promise<TaskMailSnapshot>) => {
    if (commandBusy.current) return null
    const current = generation.current
    commandBusy.current = true; setBusy(true); setLoading(false); setError(''); reads.current += 1
    try {
      const next = await operation()
      if (current !== generation.current) return null
      setSnapshot(next)
      return next
    } catch {
      if (current === generation.current) setError('操作未完成，未覆盖当前稿；如版本已变化请刷新后核对。')
      return null
    } finally {
      if (current === generation.current) { commandBusy.current = false; setBusy(false) }
    }
  }
  return { snapshot, loading, busy, error, refresh, command }
}
