import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { useAssistant } from '@/assistant/useAssistant'
import { assistantApi } from '@/assistant/api'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/assistant/api', () => ({ assistantApi: {
  sessions: vi.fn(), session: vi.fn(), tasks: vi.fn(), skills: vi.fn(), capabilities: vi.fn(), deleteSession: vi.fn(),
} }))
const room = (id: number) => ({ id, title: `讨论${id}`, messages: [], message_count: 0, updated_at: '', task_code: `TASK-${id}` })
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.getState().setAuth('test-only', 'reviewer', '审核人')
  vi.mocked(assistantApi.sessions).mockResolvedValue([room(7), room(9)])
  vi.mocked(assistantApi.session).mockImplementation(async id => room(id))
  vi.mocked(assistantApi.tasks).mockResolvedValue([])
  vi.mocked(assistantApi.skills).mockResolvedValue([])
  vi.mocked(assistantApi.capabilities).mockResolvedValue({ configured: true } as never)
})

it.each(['success', 'failure'])('a late deletion receipt leaves the newly selected room intact: %s', async outcome => {
  let finish!: () => void
  vi.mocked(assistantApi.deleteSession).mockImplementation(() => new Promise((resolve, reject) => {
    finish = () => outcome === 'success' ? resolve({ deleted: true }) : reject(new Error('删除A失败'))
  }))
  const { result } = renderHook(() => useAssistant())
  await waitFor(() => expect(result.current.loading).toBe(false))
  await act(async () => { await result.current.selectSession(7) })
  let deletion!: Promise<boolean>
  act(() => { deletion = result.current.deleteSession(7) })
  await act(async () => { await result.current.selectSession(9) })
  act(() => result.current.setSkillId('B的技能'))
  await act(async () => { finish(); await deletion })
  expect(result.current.activeId).toBe(9)
  expect(result.current.taskCode).toBe('TASK-9')
  expect(result.current.skillId).toBe('B的技能')
  expect(result.current.error).toBe('')
  expect(result.current.sessions.some(item => item.id === 7)).toBe(outcome !== 'success')
})

it('still clears the deleted room when the user stays in that room', async () => {
  vi.mocked(assistantApi.deleteSession).mockResolvedValue({ deleted: true })
  const { result } = renderHook(() => useAssistant())
  await waitFor(() => expect(result.current.loading).toBe(false))
  await act(async () => { await result.current.selectSession(7) })
  await act(async () => { expect(await result.current.deleteSession(7)).toBe(true) })
  expect(result.current.activeId).toBeNull()
  expect(result.current.sessions.some(item => item.id === 7)).toBe(false)
})

it('keeps the current room and explains a failed deletion there', async () => {
  vi.mocked(assistantApi.deleteSession).mockRejectedValue(new Error('删除未完成'))
  const { result } = renderHook(() => useAssistant())
  await waitFor(() => expect(result.current.loading).toBe(false))
  await act(async () => { await result.current.selectSession(7) })
  await act(async () => { expect(await result.current.deleteSession(7)).toBe(false) })
  expect(result.current.activeId).toBe(7)
  expect(result.current.error).toBe('删除未完成')
  expect(result.current.sessions.some(item => item.id === 7)).toBe(true)
})
