import { act, render, screen, cleanup } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AssistantRunBudget } from '@/assistant/AssistantRunBudget'
import { restoreActiveReply, restoreTerminalReplies } from '@/assistant/collaboration'

afterEach(() => { cleanup(); vi.useRealTimers() })
const run = { id: 'same-run', status: 'running', user_id: 1, session_id: 7, client_message_id: 'request', created_at: '2026-11-18T00:00:00Z', deadline_at: '2026-11-18T01:00:00Z', run_timeout_seconds: 3600 }

it('keeps processing and stop without a countdown or time-limit warning', () => {
  vi.useFakeTimers()
  render(<AssistantRunBudget run={run} action={<button>停止运行</button>} />)
  act(() => { vi.advanceTimersByTime(3_600_000) })
  expect(screen.getByText('正在处理')).toBeTruthy()
  expect(screen.getByRole('button', { name: '停止运行' })).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByText(/小时|剩余|时限/)).toBeNull()
})

it('restores a failed or stopped turn next to its original user question without resending', () => {
  const user = { id: 1, role: 'user' as const, content: '原问题', run_id: run.id, status: 'completed', steps: [], citations: [] }
  const restored = restoreTerminalReplies([user], [{ ...run, status: 'error', failure_message: '本轮已达到1小时时限。' }])
  expect(restored).toHaveLength(2)
  expect(restored[1]).toMatchObject({ run_id: run.id, status: 'error', failure_message: '本轮已达到1小时时限。', content: '' })
  expect(restoreTerminalReplies(restored, [{ ...run, status: 'error' }])).toHaveLength(2)
  expect(restoreTerminalReplies([user], [{ ...run, status: 'cancelled' }])[1].status).toBe('stopped')
})

it('restores one persisted checkpoint and keeps it when the run ends without resending', () => {
  const partial = { id: 2, role: 'assistant' as const, run_id: run.id, content: '阶段结论 [E1]', status: 'partial', steps: [], citations: [] }
  const result = restoreActiveReply([partial], [
    { id: 3, run_id: run.id, event: 'checkpoint', message: { ...partial, content: '最新阶段结论 [E1]' } },
    { id: 4, run_id: run.id, event: 'run_end', status: 'cancelled' },
  ], run)
  expect(result).toHaveLength(1)
  expect(result[0]).toMatchObject({ id: 2, content: '最新阶段结论 [E1]', status: 'stopped', streaming: false })
})
