import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { assistantApi } from '@/assistant/api'
import { collaborationApi } from '@/assistant/collaboration'
import { useAssistant } from '@/assistant/useAssistant'
import { useAuthStore } from '@/stores/auth'
import type { AssistantMessage } from '@/assistant/types'

vi.mock('@/assistant/api', async original => ({ ...await original<typeof import('@/assistant/api')>(), assistantApi: {
  sessions: vi.fn(), tasks: vi.fn(), skills: vi.fn(), capabilities: vi.fn(), createSession: vi.fn(),
} }))
afterEach(() => vi.restoreAllMocks())

it('keeps one chat and its history while each send selects its own tools and skill', async () => {
  useAuthStore.getState().setAuth('local-test', 'reviewer', '审核人员')
  const room = { id: 7, title: '同会话测试', message_count: 0, updated_at: '' }
  vi.mocked(assistantApi.sessions).mockResolvedValue([])
  vi.mocked(assistantApi.tasks).mockResolvedValue([])
  vi.mocked(assistantApi.skills).mockResolvedValue([])
  vi.mocked(assistantApi.capabilities).mockResolvedValue({ sdk: 'opencode', configured: true, rag_available: true, supports_stream: true, message: '' })
  vi.mocked(assistantApi.createSession).mockImplementation(async () => {
    vi.mocked(assistantApi.sessions).mockResolvedValue([room]); return room
  })
  const stream = vi.spyOn(collaborationApi, 'streamMessage').mockImplementation(async function* (_id, text) {
    const message: AssistantMessage = { id: crypto.randomUUID(), role: 'assistant', content: '答复：' + text,
      status: 'completed', steps: [], citations: [] }
    yield { event: 'message_end', message }
  })
  const { result } = renderHook(() => useAssistant())
  await waitFor(() => expect(result.current.loading).toBe(false))
  act(() => result.current.setSkillId('office-skill'))
  await act(async () => { await result.current.send('自由提问') })
  await act(async () => { await result.current.send('只查法规', undefined, { source_policy: 'knowledge_only', knowledge_scope: 'law' }) })
  await act(async () => { await result.current.send('继续自由研究') })
  expect(assistantApi.createSession).toHaveBeenCalledTimes(1)
  expect(result.current.activeId).toBe(7)
  expect(result.current.messages).toHaveLength(6)
  expect(stream.mock.calls.map(call => call[0])).toEqual([7, 7, 7])
  expect(stream.mock.calls.map(call => call[3])).toEqual(['office-skill', undefined, 'office-skill'])
  expect(stream.mock.calls.map(call => call[5])).toEqual([undefined, { source_policy: 'knowledge_only', knowledge_scope: 'law' }, undefined])
})

it('sends source policy and scope in the existing durable run request', async () => {
  const requests: Array<{ url: string; body?: Record<string, unknown> }> = []
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
    const path = String(url)
    requests.push({ url: path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    if (path.endsWith('/runs')) return Response.json({ id: 'run-1', session_id: 7, status: 'running' })
    if (path.includes('/events?')) return Response.json({ cursor: 1, events: [{ id: 1, run_id: 'run-1', event: 'message_end', message: { id: 1 } }], has_more: false, active_run: null })
    return Response.json({ id: 7, event_cursor: 0 })
  })
  for await (const _ of collaborationApi.streamMessage(7, '只查法规', undefined, undefined, undefined,
    { source_policy: 'knowledge_only', knowledge_scope: 'law' })) { /* consume the existing API stream */ }
  const body = requests.find(r => r.url.endsWith('/runs'))!.body!
  expect(body.source_policy).toBe('knowledge_only')
  expect(body.knowledge_scope).toBe('law')
  expect(body.skill_id).toBeNull()
  expect(requests.every(r => !r.url.includes('/rag/answers'))).toBe(true)
})
