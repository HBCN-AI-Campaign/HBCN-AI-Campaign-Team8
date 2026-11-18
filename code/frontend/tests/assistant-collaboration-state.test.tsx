import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AssistantApiError, assistantApi } from '@/assistant/api'
import { useAssistant } from '@/assistant/useAssistant'
import { useAuthStore } from '@/stores/auth'
import { collaborationApi } from '@/assistant/collaboration'
import type { AssistantSessionDetail } from '@/assistant/types'

vi.mock('@/assistant/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/assistant/api')>()
  return { ...actual, assistantApi: {
    sessions: vi.fn(), capabilities: vi.fn(), tasks: vi.fn(), skills: vi.fn(), session: vi.fn(),createSession:vi.fn(),
  } }
})
const detail: AssistantSessionDetail = {
  id: 7, title: '协作会话', message_count: 1, updated_at: '', task_code: 'TASK-1',
  shared: true, can_manage: false, active_run: null,
  messages: [{ id: 1, role: 'user', content: '已授权材料', author_name: '审核同事', status: 'completed', steps: [], citations: [] }],
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  useAuthStore.getState().setAuth('test-jwt', 'reviewer', '审核人员')
  vi.mocked(assistantApi.sessions).mockResolvedValue([detail])
  vi.mocked(assistantApi.session).mockResolvedValue(detail)
  vi.mocked(assistantApi.tasks).mockResolvedValue([])
  vi.mocked(assistantApi.skills).mockResolvedValue([])
  vi.mocked(assistantApi.capabilities).mockResolvedValue({ sdk: 'opencode-sdk', configured: true, rag_available: true, supports_stream: true, message: '就绪' })
})
afterEach(() => vi.useRealTimers())

describe('shared room authority and directory races', () => {
  it('defers a session URL task hint while preserving normal task input updates', async () => {
    const { result, rerender } = renderHook(({ task, sync }) => useAssistant(task, sync), {
      initialProps: { task: 'TASK-1', sync: true },
    })
    await act(async () => { await Promise.resolve() })
    rerender({ task: 'TASK-2', sync: false })
    expect(result.current.taskCode).toBe('TASK-1')
    rerender({ task: 'TASK-3', sync: true })
    expect(result.current.taskCode).toBe('TASK-3')
  })

  it('skill selection refresh clears a deleted skill and preserves one still available', async () => {
    const skill = { id: 'private-1-selected', name: '我的核对', desc: '检查材料', version: '1', owner: '本人', license: 'Internal', permissions: [] }
    vi.mocked(assistantApi.skills).mockResolvedValue([skill])
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    act(() => result.current.setSkillId(skill.id))
    await act(async () => { await result.current.refreshSkills() })
    expect(result.current.skillId).toBe(skill.id)

    vi.mocked(assistantApi.skills).mockResolvedValue([])
    await act(async () => { await result.current.refreshSkills() })
    expect(result.current.skillId).toBeUndefined()
    expect(result.current.skills).toEqual([])
  })

  it('does not create twice or activate a late collaboration room after a task switch',async()=>{
    let finish!: (value: typeof detail)=>void
    vi.mocked(assistantApi.createSession).mockReturnValue(new Promise(resolve=>{finish=resolve}))
    const {result}=renderHook(()=>useAssistant('TASK-1'))
    await act(async()=>{await Promise.resolve()})
    let first!:Promise<boolean>
    await act(async()=>{
      first=result.current.prepareCollaboration()
      expect(await result.current.prepareCollaboration()).toBe(false)
    })
    expect(assistantApi.createSession).toHaveBeenCalledTimes(1)
    act(()=>result.current.newConversation('TASK-2'))
    await act(async()=>{finish(detail);expect(await first).toBe(false)})
    expect(result.current.activeId).toBeNull()
    expect(result.current.taskCode).toBe('TASK-2')
  })

  it('never carries a selected skill across a new or restored conversation', async () => {
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    act(() => result.current.setSkillId('review-skill'))
    act(() => result.current.newConversation('TASK-2'))
    expect(result.current.taskCode).toBe('TASK-2')
    expect(result.current.skillId).toBeUndefined()

    act(() => result.current.setSkillId('review-skill'))
    await act(async () => { await result.current.selectSession(7) })
    expect(result.current.skillId).toBeUndefined()
  })

  it('keeps the private active run through a transient error and restores its completed reply on retry', async () => {
    const run = { id: 'recover-run', status: 'running', user_id: 1, session_id: 7, client_message_id: 'request-recover' }
    const privateRoom = { ...detail, shared: false, can_manage: true, active_run: run }
    const completed = { ...privateRoom, active_run: null, messages: [...detail.messages, {
      id: 2, run_id: run.id, role: 'assistant' as const, status: 'completed', content: '已恢复并完成核对', steps: [], citations: [],
    }] }
    vi.mocked(assistantApi.sessions).mockResolvedValue([privateRoom])
    vi.mocked(assistantApi.session)
      .mockResolvedValueOnce(privateRoom)
      .mockResolvedValueOnce(privateRoom)
      .mockRejectedValueOnce(new AssistantApiError(503, '服务暂不可用'))
      .mockResolvedValueOnce(privateRoom)
      .mockResolvedValue(completed)
    const events = vi.spyOn(collaborationApi, 'events')
      .mockResolvedValueOnce({ cursor: 2, has_more: false, active_run: run, events: [
        { id: 1, run_id: run.id, event: 'step', step: { key: 'retrieve', label: '读取授权材料', status: 'completed' } },
      ] })
      .mockResolvedValueOnce({ cursor: 4, has_more: false, active_run: run, events: [
        { id: 3, run_id: run.id, event: 'delta', delta: '仍在核对' },
      ] })
    const start = vi.spyOn(collaborationApi, 'streamMessage')
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    await act(async () => { await result.current.selectSession(7) })
    await act(async () => { await Promise.resolve() })

    expect(result.current.activeRun).toMatchObject({ id: run.id })
    expect(result.current.messages.at(-1)).toMatchObject({ streaming: true, steps: [{ key: 'retrieve' }] })
    expect(events).toHaveBeenNthCalledWith(1, 7, 0, run.id)
    expect(start).not.toHaveBeenCalled()

    await act(async () => { await vi.advanceTimersByTimeAsync(1800) })
    expect(result.current.activeRun).toMatchObject({ id: run.id })
    expect(result.current.messages.at(-1)).toMatchObject({ streaming: true, steps: [{ key: 'retrieve' }] })
    expect(result.current.error).toContain('正在尝试恢复')

    await act(async () => { await vi.advanceTimersByTimeAsync(1800) })
    expect(events).toHaveBeenNthCalledWith(2, 7, 2, run.id)
    expect(result.current.messages.at(-1)).toMatchObject({ content: '仍在核对', streaming: true })
    expect(result.current.error).toBe('')

    await act(async () => { await vi.advanceTimersByTimeAsync(1800) })
    expect(result.current.activeRun).toBeNull()
    expect(result.current.messages.at(-1)).toMatchObject({ content: '已恢复并完成核对', streaming: false })
    expect(result.current.error).toBe('')
    expect(start).not.toHaveBeenCalled()
  })

  it('clears private material and leaves the room when access is explicitly revoked', async () => {
    const run = { id: 'revoked-run', status: 'running', user_id: 1, session_id: 7, client_message_id: 'request-revoked' }
    const privateRoom = { ...detail, shared: false, can_manage: true, active_run: run }
    vi.mocked(assistantApi.sessions).mockResolvedValue([privateRoom])
    vi.mocked(assistantApi.session)
      .mockResolvedValueOnce(privateRoom)
      .mockRejectedValueOnce(new AssistantApiError(403, '禁止访问'))
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    await act(async () => { await result.current.selectSession(7) })
    await act(async () => { await Promise.resolve() })

    expect(result.current.activeId).toBeNull()
    expect(result.current.activeRun).toBeNull()
    expect(result.current.messages).toEqual([])
    expect(result.current.sessions.some((item) => item.id === 7)).toBe(false)
    expect(result.current.error).toContain('访问权限已变更')
  })

  it('recovers a private active run after reopening without submitting another model request', async () => {
    const run = { id: 'private-run', status: 'running', user_id: 1, session_id: 7, client_message_id: 'request-1' }
    const privateRoom = { ...detail, shared: false, can_manage: true, active_run: run }
    vi.mocked(assistantApi.sessions).mockResolvedValue([privateRoom])
    vi.mocked(assistantApi.session).mockResolvedValue(privateRoom)
    const events = vi.spyOn(collaborationApi, 'events').mockResolvedValue({ cursor: 2, has_more: false, active_run: run, events: [
      { id: 2, run_id: run.id, event: 'step', step: { key: 'compose', label: '生成审核建议', status: 'running' } },
    ] })
    const start = vi.spyOn(collaborationApi, 'streamMessage')
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    await act(async () => { await result.current.selectSession(7) })
    expect(result.current.shared).toBe(false)
    expect(result.current.messages.at(-1)).toMatchObject({ run_id: run.id, streaming: true })
    expect(events).toHaveBeenCalledWith(7, 0, run.id)
    await act(async () => { await result.current.send('重复提问') })
    expect(start).not.toHaveBeenCalled()
    expect(result.current.error).toContain('AI 正在工作')

    const final = { id: 2, run_id: run.id, role: 'assistant' as const, status: 'completed', content: '已完成核对', steps: [], citations: [] }
    vi.mocked(assistantApi.session).mockResolvedValue({ ...privateRoom, active_run: null, messages: [...detail.messages, final] })
    await act(async () => { await vi.advanceTimersByTimeAsync(1800) })
    expect(result.current.activeRun).toBeNull()
    expect(result.current.messages.at(-1)).toMatchObject({ content: '已完成核对', streaming: false })
    expect(start).not.toHaveBeenCalled()
  })

  it('clears cached messages when the directory removes the current room before room polling', async () => {
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    await act(async () => { await result.current.selectSession(7) })
    act(() => result.current.setSkillId('review-skill'))
    expect(result.current.messages[0].content).toBe('已授权材料')
    vi.mocked(assistantApi.sessions).mockResolvedValue([])
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(result.current.messages).toEqual([])
    expect(result.current.activeId).toBeNull()
    expect(result.current.skillId).toBeUndefined()
    expect(result.current.error).toContain('访问权限已变更')
  })

  it('uses authoritative shared-room permissions even when initial directory metadata is stale', async () => {
    vi.mocked(assistantApi.sessions).mockResolvedValue([{ ...detail, shared: false, can_manage: true }])
    const { result } = renderHook(() => useAssistant())
    await act(async () => { await Promise.resolve() })
    await act(async () => { await result.current.selectSession(7) })
    expect(result.current.shared).toBe(true)
    expect(result.current.sessions.find((item) => item.id === 7)?.can_manage).toBe(false)
  })
})


it('marks a live turn stopped only after server confirmation and allows retry after a failed stop', async () => {
  vi.mocked(assistantApi.session).mockResolvedValue({ ...detail, shared: false })
  vi.mocked(assistantApi.sessions).mockResolvedValue([{ ...detail, shared: false }])
  const run = { id: 'confirmed-stop', status: 'running', user_id: 1, session_id: 7, client_message_id: 'stop-request' }
  let signal: AbortSignal | undefined
  vi.spyOn(collaborationApi, 'streamMessage').mockImplementation(async function* (_id, _text, _task, _skill, supplied) {
    signal = supplied
    yield { event: 'run_started', run }
    await new Promise<void>(resolve => supplied!.addEventListener('abort', () => resolve(), { once: true }))
  })
  let rejectStop!: (reason: Error) => void
  const cancel = vi.spyOn(collaborationApi, 'cancel').mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectStop = reject }))
  const { result } = renderHook(() => useAssistant())
  await act(async () => { await Promise.resolve() })
  await act(async () => { await result.current.selectSession(7) })
  let send!: Promise<void>
  await act(async () => { send = result.current.send('短问题'); await Promise.resolve() })
  let stop!: Promise<void>
  act(() => { stop = result.current.stop() })
  expect(signal?.aborted).toBe(false)
  expect(result.current.messages.at(-1)?.status).toBe('running')
  await act(async () => { rejectStop(new Error('连接暂时中断')); await stop })
  expect(signal?.aborted).toBe(false)
  expect(result.current.error).toContain('停止请求未完成')
  cancel.mockResolvedValueOnce({ ...run, status: 'cancelled' })
  await act(async () => { await result.current.stop(); await send })
  expect(signal?.aborted).toBe(true)
  expect(result.current.messages.at(-1)?.status).toBe('stopped')
  expect(cancel).toHaveBeenCalledTimes(2)
})
