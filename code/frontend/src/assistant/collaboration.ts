/** Business adapter for the existing JWT API; UI comes from Ant Design / X. */
import { useAuthStore } from '@/stores/auth'
import { appPath } from '@/deployment'
import { randomId } from '@/utils'
import type { AssistantMessage, AssistantSessionDetail, AssistantSkill, AssistantStreamEvent, AssistantStep, AssistantToolActivity, AssistantTurnOptions } from './types'

export interface Expert {
  user_id: number; name: string; specialty: string; bio: string; tags: string[]
  joined: boolean; is_self: boolean; profile_source: string
}
export interface Member { user_id: number; name: string; role: 'owner' | 'contributor'; active: boolean; is_self: boolean }
export interface Run { id: string; status: string; user_id: number; session_id: number; client_message_id: string; created_at?: string; deadline_at?: string; run_timeout_seconds?: number; failure_message?: string | null }
export interface RoomEvent extends AssistantStreamEvent { id: number; run_id?: string; user_message?: AssistantMessage; status?: string }
export interface EventPage { events: RoomEvent[]; cursor: number; has_more: boolean; active_run: Run | null }
export interface LibrarySkill extends AssistantSkill { source: string; installed: boolean; update_available: boolean }
export interface CustomSkillInput { name: string; desc: string; instructions: string }
export interface CustomSkillDetail extends AssistantSkill { instructions: string; revision: number }
export type SkillInput = CustomSkillInput
export interface SkillDetail extends AssistantSkill { instructions: string }
export interface SkillPublication {
  id: string; skill_id: string; revision: number; content_sha256: string
  name: string; desc: string; instructions: string; status: 'pending' | 'approved' | 'rejected'
  submitter_name: string; reviewer_name: string | null; review_reason: string
  public_skill_id: string | null; created_at: string; decided_at: string | null; can_review: boolean
}
export interface SkillPublicationList { items: SkillPublication[]; pending_count: number; can_review: boolean }
export interface ExpertProfile { specialty: string; bio: string; tags: string[] }

export class CollaborationApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
    this.name = 'CollaborationApiError'
  }
}

// Aborting a reader (navigation/unmount) must not cancel a durable model run.
export const STOP_ASSISTANT_RUN = 'stop-assistant-run'
export const ASSISTANT_RUN_STOPPED = 'assistant-run-stop-confirmed'

export function toolStep(tool:AssistantToolActivity):AssistantStep {
  const labels:Record<string,string>={file_workspace:'处理会话文件',rag_search:'检索知识库',knowledge_base:'检索知识库',retrieve_knowledge:'检索知识库',pkulaw:'检索北大法宝',task_evidence:'读取任务材料'}
  return {key:`tool:${tool.name}`,label:labels[tool.name]||'处理资料',status:tool.status,
    detail:tool.status==='completed'?(typeof tool.result_count==='number'?`返回 ${tool.result_count} 条结果`:'工具执行完成'):tool.status==='running'?'工具正在执行':'工具执行失败'}
}

async function request<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const token = useAuthStore.getState().token
  const response = await fetch(appPath(`/api/assistant/v1${path}`), {
    method, headers: { Authorization: `Bearer ${token}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    ...(body ? { body: JSON.stringify(body) } : {}),
    signal,
  })
  if (!response.ok) {
    if (response.status === 401 && useAuthStore.getState().token === token) useAuthStore.getState().logout()
    const result = await response.json().catch(() => ({})) as { detail?: string }
    throw new CollaborationApiError(response.status, result.detail || `协作请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}

const pause = (ms: number, signal?: AbortSignal) => new Promise<void>((resolve) => {
  if (signal?.aborted) return resolve()
  const done = () => { clearTimeout(timer); signal?.removeEventListener('abort', done); resolve() }
  const timer = setTimeout(done, ms)
  signal?.addEventListener('abort', done, { once: true })
})

export const collaborationApi = {
  skillPublications: () => request<SkillPublicationList>('/skill-publications'),
  submitSkillPublication: (id: string, revision: number) => request<SkillPublication>(`/skill-library/custom/${encodeURIComponent(id)}/publication`, 'POST', { expected_revision: revision }),
  reviewSkillPublication: (id: string, decision: 'approved' | 'rejected', reason = '') => request<SkillPublication>(`/skill-publications/${encodeURIComponent(id)}/review`, 'POST', { decision, reason }),
  draftSkill: (requirement: string, current: Partial<SkillInput>) => request<SkillInput>('/workspace/skill-draft', 'POST', {requirement, current}),
  skill: (id: string) => request<SkillDetail>(`/skill-library/${encodeURIComponent(id)}`),
  createSkill: (input: SkillInput) => request<AssistantSkill>('/skill-library/custom', 'POST', input),
  updateSkill: (id: string, {revision,...input}: SkillInput & { revision: number }) => request<AssistantSkill>(`/skill-library/custom/${encodeURIComponent(id)}`, 'PUT', {...input,expected_revision:revision}),
  deleteSkill: (id: string, revision: number) => request(`/skill-library/custom/${encodeURIComponent(id)}?expected_revision=${revision}`, 'DELETE'),
  exportSkill: (id: string) => request<{ filename: string; content: string }>(`/skill-library/${encodeURIComponent(id)}/export`),
  library: () => request<LibrarySkill[]>('/skill-library'),
  installSkill: (skillId: string) => request(`/skill-library/${encodeURIComponent(skillId)}`, 'PUT'),
  uninstallSkill: (skillId: string) => request(`/skill-library/${encodeURIComponent(skillId)}`, 'DELETE'),
  createCustomSkill: (skill: CustomSkillInput) => request<AssistantSkill>('/skill-library/custom', 'POST', skill),
  customSkill: (skillId: string) => request<CustomSkillDetail>(`/skill-library/custom/${encodeURIComponent(skillId)}`),
  updateCustomSkill: (skillId: string, skill: CustomSkillInput, expectedRevision: number) => request<AssistantSkill>(
    `/skill-library/custom/${encodeURIComponent(skillId)}`, 'PUT', { ...skill, expected_revision: expectedRevision },
  ),
  deleteCustomSkill: (skillId: string, expectedRevision: number) => request<{ deleted: boolean }>(`/skill-library/custom/${encodeURIComponent(skillId)}?expected_revision=${expectedRevision}`, 'DELETE'),
  experts: (id: number|undefined, q = '') => request<Expert[]>(`/experts?${id?`session_id=${id}&`:''}q=${encodeURIComponent(q)}`),
  members: (id: number) => request<Member[]>(`/sessions/${id}/members`),
  invite: (id: number, userId: number) => request(`/sessions/${id}/members`, 'POST', { user_id: userId }),
  revoke: (id: number, userId: number) => request(`/sessions/${id}/members/${userId}`, 'DELETE'),
  myProfile: () => request<ExpertProfile>('/experts/me'),
  profile: (profile: ExpertProfile) => request('/experts/me', 'PUT', profile),
  discuss: (id: number, content: string) => request<AssistantMessage>(`/sessions/${id}/messages`, 'POST', { content }),
  events: (id: number, cursor: number, runId?: string, signal?: AbortSignal) => request<EventPage>(`/sessions/${id}/events?after_id=${cursor}${runId ? `&run_id=${encodeURIComponent(runId)}` : ''}`, 'GET', undefined, signal),
  cancel: (id: number, runId: string) => request<Run>(`/sessions/${id}/runs/${runId}/cancel`, 'POST'),
  async *streamMessage(id: number, content: string, taskCode?: string, skillId?: string, signal?: AbortSignal, options?: AssistantTurnOptions): AsyncGenerator<AssistantStreamEvent> {
    if (signal?.aborted) return
    // Snapshot cursor precedes admission: a fast model cannot finish in the gap.
    const room = await request<AssistantSessionDetail>(`/sessions/${id}`, 'GET', undefined, signal)
    if (signal?.aborted) return
    let cursor = room.event_cursor || 0
    const run = await request<Run>(`/sessions/${id}/runs`, 'POST', {
      content, task_code: taskCode || null, skill_id: skillId || null, client_message_id: randomId(),
      source_policy: options?.source_policy || 'auto', knowledge_scope: options?.knowledge_scope || 'all',
    })
    let ended = false
    try {
      yield { event: 'run_started', run }
      while (!signal?.aborted) {
        const page = await collaborationApi.events(id, cursor, run.id, signal)
        cursor = page.cursor
        for (const event of page.events) {
          if (event.run_id !== run.id) continue
          if (event.event === 'error') event.error_message = typeof event.message === 'string' ? event.message : '助手运行未完成'
          yield event
          if (event.event === 'message_end') { ended = true; return }
          if (event.event === 'run_end') {
            ended = true
            return
          }
        }
        if (!page.has_more) await pause(700, signal)
      }
    } finally {
      if (signal?.aborted && signal.reason === STOP_ASSISTANT_RUN && !ended) {
        await collaborationApi.cancel(id, run.id)
      }
    }
  },
}

/** Reconstruct only public events for the active run after a refresh. */
export function restoreActiveReply(messages: AssistantMessage[], events: RoomEvent[], active: Run | null): AssistantMessage[] {
  if (!active || messages.some((message) => message.role === 'assistant' && message.run_id === active.id && message.status === 'completed')) return messages
  const saved = messages.find(message => message.role === 'assistant' && message.run_id === active.id)
  const reply: AssistantMessage = saved ? { ...saved, streaming: true, steps: [...saved.steps], citations: [...saved.citations] } : { id: `run:${active.id}`, run_id: active.id, role: 'assistant', author_name: '慧眼助手', content: '',
    created_at:messages.at(-1)?.created_at, status: 'running', streaming: true, steps: [], citations: [] }
  for (const event of events) {
    if (event.run_id !== active.id) continue
    if (event.event === 'step' && event.step) {
      const index = reply.steps.findIndex((step) => step.key === event.step!.key)
      if (index < 0) reply.steps.push(event.step); else reply.steps[index] = event.step
    } else if (event.event === 'tool' && event.tool) {
      const step = toolStep(event.tool)
      reply.steps = [...reply.steps.filter((item) => item.key !== step.key), step]
    } else if (event.event === 'delta') reply.content += event.delta || ''
    else if (event.event === 'citations' && event.citations) reply.citations = event.citations
    else if (event.event === 'checkpoint' && event.message) {
      Object.assign(reply, event.message, { streaming: true, status: 'running' })
    } else if (event.event === 'message_end' && event.message) return [...messages.filter(item => item.run_id !== active.id || item.role !== 'assistant'), { ...event.message, streaming: false }]
    else if (event.event === 'error' || event.event === 'run_end') {
      reply.streaming = false
      if (event.event === 'error') reply.failure_message = typeof event.message === 'string' ? event.message : event.error_message
      reply.status = event.status === 'cancelled' ? 'stopped' : 'error'
      reply.steps = reply.steps.map((step) => step.status === 'running' ? { ...step, status: 'error' } : step)
    }
  }
  return [...messages.filter(item => item.run_id !== active.id || item.role !== 'assistant'), reply]
}

/** Terminal runs carry a public failure summary, never raw upstream errors. */
export function restoreTerminalReplies(messages: AssistantMessage[], runs: Run[] = []): AssistantMessage[] {
  const restored = [...messages]
  for (const run of runs) {
    if (!['error', 'cancelled'].includes(run.status) || restored.some(message => message.role === 'assistant' && message.run_id === run.id)) continue
    const reply: AssistantMessage = { id: `run:${run.id}`, run_id: run.id, role: 'assistant', content: '',
      created_at: run.created_at, status: run.status === 'cancelled' ? 'stopped' : 'error',
      failure_message: run.failure_message || undefined, streaming: false, steps: [], citations: [] }
    const userIndex = restored.findIndex(message => message.role === 'user' && message.run_id === run.id)
    if (userIndex >= 0) restored.splice(userIndex + 1, 0, reply)
    else restored.push(reply)
  }
  return restored
}
