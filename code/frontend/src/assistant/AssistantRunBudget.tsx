import type { ReactNode } from 'react'
import type { Run } from './collaboration'

export function AssistantRunBudget({ action }: { run: Run; action?: ReactNode }) {
  return <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
    <span>正在处理</span>{action}
  </div>
}
