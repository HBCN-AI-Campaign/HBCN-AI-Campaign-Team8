import { useEffect, useState, type ReactNode } from 'react'
import { Alert } from 'antd'
import type { Run } from './collaboration'

// This clock only informs the reader. The server owns completion and cancellation.
export function AssistantRunBudget({ run, action }: { run: Run; action?: ReactNode }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    setNow(Date.now())
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [run.id])
  const started = Date.parse(run.created_at || '')
  const deadline = run.deadline_at ? Date.parse(run.deadline_at) : started + (run.run_timeout_seconds || 3600) * 1000
  const remaining = Number.isFinite(deadline) ? Math.max(0, Math.ceil((deadline - now) / 1000)) : null
  const nearing = remaining !== null && remaining <= 60
  return <Alert type={nearing ? 'warning' : 'info'} showIcon
    message="本轮最长 1 小时，提前完成即返回" action={action}
    description={<>
      <span aria-live="off">{remaining === null ? '正在同步运行时间' : remaining === 0 ? '正在确认本轮最终状态' : `剩余 ${Math.floor(remaining / 60)} 分 ${remaining % 60} 秒`}</span>
      {nearing && <p role="alert">即将达到本轮时限，可继续等待或停止。</p>}
    </>} />
}
