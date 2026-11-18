import { act, render, screen, cleanup } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { AssistantRunBudget } from '@/assistant/AssistantRunBudget'
import { restoreTerminalReplies } from '@/assistant/collaboration'

afterEach(() => { cleanup(); vi.useRealTimers() })
const run = { id: 'same-run', status: 'running', user_id: 1, session_id: 7, client_message_id: 'request', created_at: '2026-11-18T00:00:00Z', deadline_at: '2026-11-18T01:00:00Z', run_timeout_seconds: 3600 }

it('warns once at the last minute and refreshes the same deadline without locally ending a run', () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-11-18T00:58:59Z'))
  const { unmount } = render(<AssistantRunBudget run={run} action={<button>停止运行</button>} />)
  expect(screen.queryByText('即将达到本轮时限，可继续等待或停止。')).toBeNull()
  act(() => { vi.advanceTimersByTime(1000) })
  const warning = screen.getByText('即将达到本轮时限，可继续等待或停止。')
  act(() => { vi.advanceTimersByTime(1000) })
  expect(screen.getByText('即将达到本轮时限，可继续等待或停止。')).toBe(warning)
  unmount()
  render(<AssistantRunBudget run={run} />)
  expect(screen.getByText('剩余 0 分 59 秒')).toBeTruthy()
  act(() => { vi.advanceTimersByTime(59000) })
  expect(screen.getByText('正在确认本轮最终状态')).toBeTruthy()
  expect(screen.queryByText('执行失败')).toBeNull()
})

it('restores a failed or stopped turn next to its original user question without resending', () => {
  const user = { id: 1, role: 'user' as const, content: '原问题', run_id: run.id, status: 'completed', steps: [], citations: [] }
  const restored = restoreTerminalReplies([user], [{ ...run, status: 'error', failure_message: '本轮已达到1小时时限。' }])
  expect(restored).toHaveLength(2)
  expect(restored[1]).toMatchObject({ run_id: run.id, status: 'error', failure_message: '本轮已达到1小时时限。', content: '' })
  expect(restoreTerminalReplies(restored, [{ ...run, status: 'error' }])).toHaveLength(2)
  expect(restoreTerminalReplies([user], [{ ...run, status: 'cancelled' }])[1].status).toBe('stopped')
})
