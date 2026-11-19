import { useCallback, useEffect, useRef, useState } from 'react'
import { useAuthStore } from '@/stores/auth'
import { randomId } from '@/utils'
import { AssistantApiError, assistantApi } from './api'
import { CollaborationApiError, collaborationApi, restoreActiveReply, restoreTerminalReplies, ASSISTANT_RUN_STOPPED, toolStep } from './collaboration'
import type { Run } from './collaboration'
import type { MembershipEvent, AssistantCapabilities, AssistantMessage, AssistantSession, AssistantSkill, AssistantStep, AssistantTaskOption, AssistantTurnOptions } from './types'

const errorText = (error: unknown) => error instanceof Error ? error.message : '助手请求失败，请稍后重试'
const accessWasRevoked = (error: unknown) =>
  (error instanceof AssistantApiError || error instanceof CollaborationApiError) && [401, 403, 404].includes(error.status)

function upsertStep(steps: AssistantStep[], step: AssistantStep): AssistantStep[] {
  return steps.some((item) => item.key === step.key)
    ? steps.map((item) => item.key === step.key ? step : item)
    : [...steps, step]
}

// Older stored replies may contain both running and completed events for one key.
function restoredMessage(message: AssistantMessage): AssistantMessage {
  return { ...message, streaming: false, steps: message.steps.reduce(upsertStep, []) }
}

/** React lifecycle adapter for the existing authenticated JSON/SSE contract. */
export function useAssistant(initialTask = '', syncInitialTask = true) {
  const role = useAuthStore((state) => state.role)
  const [sessions, setSessions] = useState<AssistantSession[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [membershipEvents,setMembershipEvents]=useState<MembershipEvent[]>([])
  const [messages, setMessages] = useState<AssistantMessage[]>([])
  const [capabilities, setCapabilities] = useState<AssistantCapabilities | null>(null)
  const [capabilitiesLoading, setCapabilitiesLoading] = useState(true)
  const [tasks, setTasks] = useState<AssistantTaskOption[]>([])
  const [skills, setSkills] = useState<AssistantSkill[]>([])
  const [taskCode, setTaskCode] = useState(initialTask)
  const [skillId, setSkillId] = useState<string>()
  const [loading, setLoading] = useState(true)
  const [switching, setSwitching] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [activeRun, setActiveRun] = useState<Run | null>(null)
  const stream = useRef<AbortController | null>(null)
  const discussionLock = useRef(false)
  const stopRequested = useRef(false)
  const cancelling = useRef(false)
  const generation = useRef(0)
  const currentActiveId = useRef(activeId)
  currentActiveId.current = activeId
  const replay = useRef<{ runId: string; cursor: number; events: import('./collaboration').RoomEvent[] } | null>(null)
  const shared = sessions.some((item) => item.id === activeId && item.shared)

  useEffect(() => {
    if (syncInitialTask && activeId === null && !stream.current) setTaskCode(initialTask)
  }, [initialTask, activeId, syncInitialTask])

  const refreshSession = useCallback(async () => {
    if (activeId === null) return
    const request = generation.current
    try {
      const detail = await assistantApi.session(activeId)
      if(request!==generation.current)return
      // A membership refresh must remain visible while a model stream is in flight.
      if(stream.current){
        setMembershipEvents(detail.membership_events||[])
        setSessions(items=>items.map(item=>item.id===detail.id?detail:item))
        return
      }
      let restored = restoreTerminalReplies(detail.messages.map(restoredMessage), detail.runs)
      if (detail.active_run) {
        const cache = replay.current?.runId === detail.active_run.id ? replay.current : { runId: detail.active_run.id, cursor: 0, events: [] }
        // Full active-run reconstruction is bounded by the server run timeout.
        for (let page = 0; page < 50; page++) {
          const result = await collaborationApi.events(activeId, cache.cursor, detail.active_run.id)
          cache.events.push(...result.events)
          cache.cursor = result.cursor
          if (!result.has_more) break
        }
        replay.current = cache
        restored = restoreActiveReply(restored, cache.events, detail.active_run)
      } else replay.current = null
      if (request !== generation.current || stream.current) return
      setMessages(restored)
      setMembershipEvents(detail.membership_events || [])
      setActiveRun(detail.active_run || null)
      setSessions((items) => items.map((item) => item.id === detail.id ? detail : item))
      setError('')
    } catch (cause) {
      if (request === generation.current) {
        if (accessWasRevoked(cause)) {
          setSessions((items) => items.filter((item) => item.id !== activeId))
          setMessages([])
          setMembershipEvents([])
          setActiveRun(null)
          setActiveId(null)
          setTaskCode('')
          setSkillId(undefined)
          replay.current = null
          setError('此会话的访问权限已变更，请重新选择会话。')
        } else {
          setError('连接暂时中断，正在尝试恢复本轮状态；请勿重复发送。')
        }
      }
    }
  }, [activeId])

  useEffect(() => {
    if ((!shared && !activeRun) || activeId === null || sending) return
    let busy = false
    const poll = () => {
      if (busy || document.visibilityState === 'hidden') return
      busy = true
      void refreshSession().finally(() => { busy = false })
    }
    poll()
    const timer = setInterval(poll, 1800)
    return () => clearInterval(timer)
  }, [shared, activeRun?.id, activeId, sending, refreshSession])

  useEffect(() => {
    let current = true
    const timer = setInterval(() => {
      if (document.visibilityState === 'hidden' || stream.current) return
      const request = generation.current
      void assistantApi.sessions().then((items) => {
        if (!current || request !== generation.current) return
        setSessions(items)
        // A directory response can arrive before the room refresh. Do not stop
        // polling a revoked room while leaving its cached material on screen.
        if (activeId !== null && !items.some((item) => item.id === activeId)) {
          generation.current += 1
          setMessages([])
          setMembershipEvents([])
          setActiveRun(null)
          replay.current = null
          setActiveId(null)
          setTaskCode('')
          setSkillId(undefined)
          setError('此会话的访问权限已变更，请重新选择会话。')
        }
      }).catch(() => undefined)
    }, 5000)
    return () => { current = false; clearInterval(timer) }
  }, [activeId])

  useEffect(() => {
    let current = true
    setCapabilitiesLoading(true)
    void assistantApi.capabilities().then((value) => {
      if (current) setCapabilities(value)
    }).catch((cause) => {
      if (current) setNotice(`问答能力读取失败：${errorText(cause)}`)
    }).finally(() => { if (current) setCapabilitiesLoading(false) })
    void Promise.allSettled([
      assistantApi.sessions(),
      assistantApi.tasks(role === 'operator'), assistantApi.skills(),
    ]).then(([history, availableTasks, availableSkills]) => {
      if (!current) return
      if (history.status === 'fulfilled') setSessions(history.value)
      else setError(errorText(history.reason))
      if (availableTasks.status === 'fulfilled') setTasks(availableTasks.value)
      if (availableSkills.status === 'fulfilled') setSkills(availableSkills.value)
      if (availableTasks.status === 'rejected' || availableSkills.status === 'rejected') {
        setNotice('任务或技能目录暂不可用；仍可发起普通问答。')
      }
      setLoading(false)
    })
    return () => { current = false }
  }, [role])

  useEffect(() => () => {
    generation.current += 1
    stream.current?.abort()
  }, [])

  const refreshCapabilities = useCallback(async () => {
    setCapabilitiesLoading(true)
    try {
      setCapabilities(await assistantApi.capabilities())
      setNotice('')
    } catch (cause) { setNotice(errorText(cause)) }
    finally { setCapabilitiesLoading(false) }
  }, [])

  const refreshSkills = useCallback(async () => {
    const available = await assistantApi.skills()
    setSkills(available)
    setSkillId(selected => available.some(skill => skill.id === selected) ? selected : undefined)
    return available
  }, [])

  const newConversation = useCallback((nextTask = '') => {
    if (stream.current) return
    generation.current += 1
    setSwitching(false)
    setActiveId(null)
    setMessages([])
          setMembershipEvents([])
    setActiveRun(null)
    replay.current = null
    setTaskCode(nextTask)
    setSkillId(undefined)
    setError('')
  }, [])

  const selectSession = useCallback(async (id: number) => {
    if (stream.current) return false
    const request = ++generation.current
    setSwitching(true)
    setError('')
    try {
      const session = await assistantApi.session(id)
      if (request !== generation.current) return false
      setSessions((items) => items.some((item) => item.id === id)
        ? items.map((item) => item.id === id ? session : item) : [session, ...items])
      setActiveId(id)
      setMessages(restoreTerminalReplies(session.messages.map(restoredMessage), session.runs))
      setMembershipEvents(session.membership_events || [])
      setActiveRun(session.active_run || null)
      setTaskCode(session.task_code || '')
      setSkillId(undefined)
      return true
    } catch (cause) {
      if (request === generation.current) setError(errorText(cause))
      return false
    } finally {
      if (request === generation.current) setSwitching(false)
    }
  }, [])

  // Persist the selected task context for collaboration without asking the model first.
  const preparingWorkspace = useRef<number|null>(null)
  const prepareWorkspace = useCallback(async (): Promise<number|null> => {
    if(activeId!==null)return activeId
    const request=generation.current
    if(loading||switching||stream.current||preparingWorkspace.current===request)return null
    preparingWorkspace.current=request
    setSwitching(true);setError('')
    try{
      const created=await assistantApi.createSession('新会话',taskCode)
      if(request!==generation.current)return null
      setSessions(items=>[created,...items.filter(item=>item.id!==created.id)])
      setActiveId(created.id)
      return created.id
    }catch(cause){if(request===generation.current)setError(errorText(cause));return null}
    finally{
      if(preparingWorkspace.current===request)preparingWorkspace.current=null
      if(request===generation.current)setSwitching(false)
    }
  },[activeId,taskCode,loading,switching])
  const prepareCollaboration = useCallback(async()=>Boolean(taskCode&&await prepareWorkspace()),[taskCode,prepareWorkspace])

  const deleteSession = useCallback(async (id: number) => {
    if (stream.current) return false
    const request = generation.current
    try {
      await assistantApi.deleteSession(id)
      setSessions((items) => items.filter((item) => item.id !== id))
      if (currentActiveId.current === id) newConversation()
      return true
    } catch (cause) { if (request === generation.current) setError(errorText(cause)) }
    return false
  }, [activeId, newConversation])

  const send = useCallback(async (text: string, accepted?: () => void, options?: AssistantTurnOptions) => {
    const content = text.trim()
    if (!content || loading || switching || stream.current) return
    if (activeRun) {
      setError('当前会话的 AI 正在工作，请等待完成或先停止运行。')
      return
    }
    stopRequested.current = false
    const controller = new AbortController()
    stream.current = controller
    setSending(true)
    setError('')
    const request = generation.current
    let localId: string | undefined
    let ended = false
    let acceptedDraft = false
    const update = (apply: (message: AssistantMessage) => AssistantMessage) => {
      if (request === generation.current) {
        setMessages((items) => items.map((item) => item.id === localId ? apply(item) : item))
      }
    }
    try {
      let id = activeId
      if (id === null) {
        const created = await assistantApi.createSession('新会话', taskCode)
        if (controller.signal.aborted) return
        id = created.id
        setActiveId(id)
        setSessions((items) => [created, ...items])
      }
      if (controller.signal.aborted) return
      localId = `reply:${randomId()}`
      const user: AssistantMessage = { id: `user:${localId}`, role: 'user', task_code: taskCode, created_at:new Date().toISOString(), author_name:useAuthStore.getState().displayName, content, status: 'completed', steps: [], citations: [] }
      const reply: AssistantMessage = { id: localId, created_at:new Date().toISOString(), role: 'assistant', task_code: taskCode, content: '', status: 'running', streaming: true, steps: [], citations: [] }
      setMessages((items) => [...items, user, reply])
      for await (const event of collaborationApi.streamMessage(id, content, taskCode,
        options?.source_policy === 'knowledge_only' ? undefined : skillId, controller.signal, options)) {
        if (controller.signal.aborted) break
        if (!acceptedDraft) { accepted?.(); acceptedDraft = true }
        if (event.event === 'run_started' && event.run) {
          if (request === generation.current) setActiveRun(event.run)
          update(message => ({ ...message, run_id: event.run!.id }))
          if (stopRequested.current) {
            const cancelled = await collaborationApi.cancel(id, event.run.id)
            if (cancelled.status === 'cancelled') {
              controller.abort(ASSISTANT_RUN_STOPPED)
              if (request === generation.current) { setActiveRun(null); setNotice('') }
              break
            }
          }
        } else if (event.event === 'step' && event.step) {
          update((message) => ({ ...message, steps: upsertStep(message.steps, event.step!) }))
        } else if (event.event === 'tool' && event.tool) {
          const step = toolStep(event.tool)
          update((message) => ({ ...message, steps: upsertStep(message.steps, step) }))
        } else if (event.event === 'delta') {
          update((message) => ({ ...message, content: message.content + (event.delta || '') }))
        } else if (event.event === 'citations' && event.citations) {
          update((message) => ({ ...message, citations: event.citations! }))
        } else if (event.event === 'checkpoint' && event.message) {
          update(message => ({ ...message, ...restoredMessage(event.message!), id: message.id, streaming: true, status: 'running' }))
        } else if (event.event === 'message_end' && event.message) {
          ended = true
          if (request === generation.current) setActiveRun(null)
          update(() => restoredMessage(event.message!))
          break
        } else if (event.event === 'run_end') {
          ended = true
          if (request === generation.current) setActiveRun(null)
          update(message => ({ ...message, streaming: false, status: event.status === 'cancelled' ? 'stopped' : 'error' }))
          break
        } else if (event.event === 'error') {
          throw new Error(event.error_message || '助手请求失败')
        }
        // Reasoning and unknown events are never appended to the final answer.
      }
      if (!ended && !controller.signal.aborted) throw new Error('连接暂时中断，正在尝试恢复本轮状态；请勿重复发送。')
    } catch (cause) {
      if (!controller.signal.aborted) {
        setError(errorText(cause))
        update((message) => ({ ...message, status: 'error', failure_message: errorText(cause), streaming: false,
          steps: message.steps.map((step) => step.status === 'running' ? { ...step, status: 'error', detail: '本轮执行中断' } : step),
        }))
      }
    } finally {
      if (controller.signal.aborted) {
        update((message) => ({
          ...message, streaming: false, status: 'stopped',
          steps: message.steps.map((step) => step.status === 'running' ? { ...step, status: 'error', detail: '已停止接收' } : step),
        }))
      }
      if (request === generation.current) {
        setSending(false)
        void assistantApi.sessions().then((items) => {
          if (request === generation.current) setSessions(items)
        }).catch(() => undefined)
      }
      if (stopRequested.current) { stopRequested.current = false; if (request === generation.current) setNotice('') }
      if (stream.current === controller) stream.current = null
    }
  }, [activeId, loading, switching, taskCode, skillId, activeRun])

  const discuss = useCallback(async (content: string, accepted?: () => void) => {
    if (!content.trim() || activeId === null || discussionLock.current) return
    discussionLock.current = true
    const request = generation.current
    try {
      await collaborationApi.discuss(activeId, content.trim())
      if (request !== generation.current) return
      accepted?.()
      await refreshSession()
    } catch (cause) { if (request === generation.current) setError(errorText(cause)) }
    finally { discussionLock.current = false }
  }, [activeId, refreshSession])

  return {
    sessions, activeId, messages, membershipEvents, capabilities, tasks, skills, taskCode, skillId,
    loading, capabilitiesLoading, switching, sending, error, notice, setSkillId, setError,
    refreshCapabilities, refreshSkills, newConversation, selectSession, deleteSession, send,
    shared, activeRun, setTaskCode, refreshSession, discuss, prepareCollaboration, prepareWorkspace,
    stop: async () => {
      if (cancelling.current) return
      if (!activeRun || activeId === null) {
        if (stream.current) { stopRequested.current = true; setNotice('正在停止本轮运行…') }
        return
      }
      cancelling.current = true
      try {
        const cancelled = await collaborationApi.cancel(activeId, activeRun.id)
        if (cancelled.status !== 'cancelled') { await refreshSession(); return }
        stream.current?.abort(ASSISTANT_RUN_STOPPED)
        setActiveRun(null)
      } catch (cause) { setError(`停止请求未完成：${errorText(cause)}`) }
      finally { cancelling.current = false }
    },
  }
}
