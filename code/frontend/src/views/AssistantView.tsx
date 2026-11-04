import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Bubble, Conversations, Sender, ThoughtChain, XProvider } from '@ant-design/x'
import { Alert, App, Badge, Button, Collapse, Drawer, Empty, Segmented, Select, Skeleton, Space, Tag, Tooltip, Typography } from 'antd'
import { CheckCircleOutlined, CloseCircleOutlined, StopOutlined, DeleteOutlined, DownOutlined, FileSearchOutlined, FileTextOutlined, HistoryOutlined, LoadingOutlined, MailOutlined, MoreOutlined, MinusOutlined, PlusOutlined, ReloadOutlined, TeamOutlined, ThunderboltOutlined, TranslationOutlined, UserOutlined } from '@ant-design/icons'
import { renderMarkdownWithEvidence } from '@/assistant/markdown'
import { useAssistant } from '@/assistant/useAssistant'
import type { AssistantCitation, AssistantMessage } from '@/assistant/types'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { FieldSource } from '@/types'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { ConversationFiles } from '@/assistant/ConversationFiles'
import { SkillLibraryDrawer } from '@/assistant/SkillLibraryDrawer'
import { collaborationApi } from '@/assistant/collaboration'
import { isRagLocator, ragScopeOptions, type RagScope, type RagAnswer, type RagSource } from '@/assistant/ragApi'
import { useKnowledgeHistory } from '@/assistant/useKnowledgeHistory'
import { KnowledgeLibrary, KnowledgeSource } from '@/assistant/KnowledgeLibrary'
import { MemberPresence } from '@/assistant/MemberPresence'
import { avatarFor } from '@/assistant/avatar'
import { useAuthStore } from '@/stores/auth'
import { accountDisplayName } from '@/accountLabels'
import './AssistantView.css'
import '@/assistant/assistant-panels.css'

const suggestions = [
  { title: '翻译与解释', prompt: '请翻译并解释下面这段内容，保留专业术语、金额和日期；上下文不足时请说明：', caption: '读懂术语与跨语言表达', icon: <TranslationOutlined /> },
  { title: '总结材料', prompt: '请总结下面这段材料，整理关键事实、待办事项和需要确认的问题，不补充原文没有的信息：', caption: '提炼重点与待办事项', icon: <FileTextOutlined /> },
  { title: '起草邮件', prompt: '请根据以下背景起草一封清晰、礼貌的工作邮件；缺少收件人、目的或关键事实时请先说明：', caption: '整理思路与沟通表达', icon: <MailOutlined /> },
]

function externalSource(url?: string): string | undefined {
  if (!url) return undefined
  try {
    const parsed = new URL(url)
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.href : undefined
  } catch { return undefined }
}

function AssistantReply({ message }: { message: AssistantMessage }) {
  const [expanded, setExpanded] = useState(Boolean(message.streaming))
  const [sourcesExpanded, setSourcesExpanded] = useState(false)
  const [ragCitation,setRagCitation]=useState<RagSource|null>(null)
  const [previewCitation, setPreviewCitation] = useState<AssistantCitation | null>(null)
  const [citationAnnouncement, setCitationAnnouncement] = useState('')
  const sourceList = useRef<HTMLOListElement>(null)
  const pendingReference = useRef<string>()
  const citationOrigin = useRef<HTMLAnchorElement | null>(null)
  const scrollToReference = (reference: string) => {
    const target = sourceList.current?.querySelector<HTMLElement>(`[data-reference-id="${reference}"]`)
    const panel = target?.closest<HTMLElement>('.ant-collapse-content-box')
    const chat = target?.closest<HTMLElement>('.hy-chat-scroll')
    if (!target || !panel || !chat) return

    const chatBounds = chat.getBoundingClientRect()
    const panelBounds = panel.getBoundingClientRect()
    if (panelBounds.top < chatBounds.top) chat.scrollTop -= chatBounds.top - panelBounds.top
    else if (panelBounds.bottom > chatBounds.bottom) chat.scrollTop += panelBounds.bottom - chatBounds.bottom

    const targetBounds = target.getBoundingClientRect()
    const visiblePanelBounds = panel.getBoundingClientRect()
    panel.scrollTop += targetBounds.top - visiblePanelBounds.top - 8
    target.focus({ preventScroll: true })
    const citation = message.citations.find((item) => item.reference_id === reference)
    const label = citation?.label || citation?.source || '审核依据'
    const page = citation?.page != null ? `，第 ${citation.page} 页` : ''
    const conciseLabel = Array.from(label).slice(0, 60).join('') + (Array.from(label).length > 60 ? '…' : '')
    setCitationAnnouncement(`已定位到依据 ${reference}：${conciseLabel}${page}。`)
  }
  useEffect(() => { setExpanded(Boolean(message.streaming)) }, [message.streaming])
  useEffect(() => {
    const reference = pendingReference.current
    if (!sourcesExpanded || !reference) return
    const timer = window.setTimeout(() => {
      scrollToReference(reference)
      pendingReference.current = undefined
    }, 220)
    return () => window.clearTimeout(timer)
  }, [sourcesExpanded, message.id])
  const failed = message.status === 'error' || message.status === 'stopped'
  const evidenceWarnings = message.steps.filter((step) => /^(retrieval-warning-|citation-warning-)/.test(step.key))
  const messageKey = String(message.id).replace(/[^a-zA-Z0-9_-]/g, '-')
  const jumpToReference = (reference: string, origin: HTMLAnchorElement) => {
    pendingReference.current = reference
    citationOrigin.current = origin
    if (sourcesExpanded) {
      window.setTimeout(() => {
        scrollToReference(reference)
        pendingReference.current = undefined
      }, 0)
    } else setSourcesExpanded(true)
  }
  const previewSource: FieldSource | null = previewCitation?.pdf_file ? {
    pdf_file: previewCitation.pdf_file,
    doc_code: previewCitation.doc_code || previewCitation.label || previewCitation.source,
    page: Number.isInteger(previewCitation.page) && Number(previewCitation.page) > 0 ? Number(previewCitation.page) : 1,
    bbox: [],
  } : null
  return (
    <div className="hy-reply">
      {message.steps.some(step=>step.key==='source-policy'&&step.label==='只查知识库')&&<Tag color="blue">只查知识库 · 未联网搜索</Tag>}
      <span className="hy-sr-only" role="status" aria-live="polite" aria-atomic="true">{citationAnnouncement}</span>
      {message.steps.length > 0 && <Collapse
        className="hy-execution" size="small" ghost
        activeKey={expanded ? ['execution'] : []}
        onChange={(keys) => setExpanded(keys.includes('execution'))}
        items={[{
          key: 'execution',
          label: <span>{message.streaming ? <LoadingOutlined spin /> : message.status === 'error' ? <CloseCircleOutlined className="hy-error" /> : message.status === 'stopped' ? <StopOutlined /> : <CheckCircleOutlined />} {message.streaming ? '正在执行' : message.status === 'error' ? '执行失败' : message.status === 'stopped' ? '已停止' : '执行完成'} · {message.steps.length} 项操作</span>,
          children: <ThoughtChain items={message.steps.map((step) => ({
            key: step.key, title: step.label, description: step.detail,
            status: step.status === 'running' ? 'pending' : step.status === 'completed' ? 'success' : 'error',
          }))} />,
        }]}
      />}
      {message.content ? <div className="hy-markdown" onClick={(event) => {
        const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('[data-citation-reference]')
        if (!link) return
        event.preventDefault()
        const reference = link.dataset.citationReference
        if (reference) jumpToReference(reference, link)
      }} dangerouslySetInnerHTML={{ __html: renderMarkdownWithEvidence(message.content, message.citations, message.id) }} />
        : <span className="hy-muted">{message.streaming ? '正在准备答复…' : failed ? '本轮未获得完整答复，请重新发送。' : '暂无答复内容'}</span>}
      {message.status === 'stopped' && <p className="hy-muted">已停止接收，此答复可能不完整。</p>}
      {message.status === 'error' && <p className="hy-error">本轮未完成，请查看下方错误提示后重试。</p>}
      {evidenceWarnings.length > 0 && <Alert type="warning" showIcon
        message="本轮依据存在限制"
        description={evidenceWarnings.map((step) => <p key={step.key}>{step.detail || step.label}</p>)}
      />}
      {message.citations.length > 0 && <Collapse className="hy-sources" size="small" ghost
        activeKey={sourcesExpanded ? ['sources'] : []}
        onChange={(keys) => setSourcesExpanded(keys.includes('sources'))}
        items={[{
        key: 'sources', label: `参考依据 · ${message.citations.length} 条`,
        children: <ol ref={sourceList} aria-label={`本轮参考依据，共 ${message.citations.length} 条`}>{message.citations.map((citation, index) => <li key={`${citation.id}:${index}`}
          id={citation.reference_id && /^E\d+$/.test(citation.reference_id) ? `assistant-citation-${messageKey}-${citation.reference_id}` : undefined}
          data-reference-id={citation.reference_id && /^E\d+$/.test(citation.reference_id) ? citation.reference_id : undefined}
          tabIndex={citation.reference_id && /^E\d+$/.test(citation.reference_id) ? -1 : undefined}
          onKeyDown={(event) => {
            if (event.key !== 'Escape' || !citationOrigin.current) return
            event.preventDefault()
            const origin = citationOrigin.current
            setSourcesExpanded(false)
            window.setTimeout(() => {
              if (origin.isConnected) origin.focus()
            }, 220)
          }}>
          {citation.reference_id && <Tag>{`[${citation.reference_id}]`}</Tag>}
          <strong>{citation.label || citation.source}</strong>
          {citation.page != null && <Tag>第 {citation.page} 页</Tag>}
          {citation.detail && <p>{citation.detail}</p>}
          <Space size={8} wrap>
            <small>{citation.source}</small>
            {(isRagLocator(citation.reader_url) || isRagLocator(citation.source_url)) && <Button size="small" type="link" onClick={()=>setRagCitation({document_id:citation.document_id,document_name:citation.label,chunk_id:citation.chunk_id,reader_url:isRagLocator(citation.reader_url)?citation.reader_url:undefined,source_url:isRagLocator(citation.source_url)?citation.source_url:undefined,page:citation.page})}>查看来源</Button>}
            {(externalSource(citation.source_url) || externalSource(citation.reader_url)) && <Button size="small" type="link" href={externalSource(citation.source_url) || externalSource(citation.reader_url)} target="_blank" rel="noopener noreferrer">打开原始网页</Button>}
            {citation.pdf_file && <Tooltip title={citation.page != null ? `打开 ${citation.doc_code || citation.label} 原件，第 ${citation.page} 页` : '引用未标定页码，将从原件第 1 页打开'}>
              <Button size="small" type="link" icon={<FileSearchOutlined />}
                aria-label={`打开${citation.doc_code || citation.label || '任务材料'}原件`}
                onClick={() => setPreviewCitation(citation)}>查看原件</Button>
            </Tooltip>}
          </Space>
        </li>)}</ol>,
      }]} />}
      {ragCitation&&<KnowledgeSource source={ragCitation} onClose={()=>setRagCitation(null)}/>}
      {previewCitation && <PdfSourceViewer
        visible={Boolean(previewSource)} source={previewSource}
        title={`${previewCitation.doc_code || previewCitation.label || '任务材料'}原件`}
        onClose={() => setPreviewCitation(null)}
      />}
      {message.content && !message.streaming && <Typography.Paragraph className="hy-copy" copyable={{ text: message.content }}>复制答复</Typography.Paragraph>}
    </div>
  )
}

function KnowledgeAnswer({result,id}:{result:RagAnswer;id:string}) {
  const citations:AssistantCitation[]=result.sources.map((item,index)=>({
    id:`knowledge-${index}`,reference_id:`E${item.citation??index+1}`,
    label:item.document_name||'知识库原文',source:item.document_name||'知识库',
    detail:item.content,page:item.page,document_id:item.document_id,chunk_id:item.chunk_id,
    reader_url:item.reader_url,source_url:item.source_url,
  }))
  const content=result.answer.replace(/\[(\d+)\]/g,(match,number:string)=>citations.some(item=>item.reference_id===`E${number}`)?`[E${number}]`:match)
  return <section className="hy-knowledge-answer" aria-label="知识库答复">
    <p className="hy-knowledge-question">{result.query}</p>
    <AssistantReply message={{id,role:'assistant',status:'completed',content,citations,
      steps:(result.warnings||[]).map((detail,index)=>({key:`retrieval-warning-${index}`,label:'知识库提示',detail,status:'completed'}))}}/>
  </section>
}

export default function AssistantView({floating=false,taskCode='',onCollapse}:{floating?:boolean;taskCode?:string;onCollapse?:()=>void}={}) {
  const [query, setQuery] = useSearchParams()
  const assistant = useAssistant(floating ? taskCode : query.get('task_code') || query.get('task') || '')
  const { modal } = App.useApp()
  const [draft, setDraft] = useState('')
  const [uploadingAttachment, setUploadingAttachment] = useState(false)
  const [showJumpToLatest, setShowJumpToLatest] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [skillsOpen, setSkillsOpen] = useState(false)
  const [collaborationOpen, setCollaborationOpen] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [messageMode, setMessageMode] = useState('问 AI')
  const [knowledgeScope, setKnowledgeScope] = useState<RagScope|'all'>('all')
  const role = useAuthStore((state) => state.role)
  const token = useAuthStore((state) => state.token)
  const knowledgeHistory = useKnowledgeHistory(token, assistant.taskCode ? `task-${assistant.taskCode}` : 'office')
  const scrollArea = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const previousActiveId = useRef(assistant.activeId)
  const initialRouteSession = useRef(floating?null:query.get('session_id'))
  const initialSessionPending = useRef(!floating&&Boolean(query.get('session_id')))
  const hydratedRouteSession = useRef<string | null>(null)
  const pendingRouteSession = useRef<string | null>(null)
  const disabled = assistant.loading || assistant.switching || assistant.sending
  const activeSession = assistant.sessions.find((item) => item.id === assistant.activeId)
  const activeSkill = assistant.skills.find((skill) => skill.id === assistant.skillId)
  const requestedSession = floating?null:query.get('session_id')
  const waitingForRun = Boolean(assistant.activeRun) && !(assistant.shared && messageMode === '发给成员')

  const resetComposer = () => {
    setDraft('')
    setMessageMode('问 AI')
    assistant.setSkillId(undefined)
  }

  const changeConversation = (switchContext: () => void) => {
    const apply = () => {
      switchContext()
      resetComposer()
      follow.current = true
      setShowJumpToLatest(false)
    }
    if (!draft.trim()) { apply(); return }
    modal.confirm({
      title: '当前草稿尚未发送',
      content: '切换任务或会话会清空这段草稿，避免把问题带到另一个审核上下文。',
      okText: '清空并切换', cancelText: '继续编辑',
      onOk: apply,
    })
  }

  useEffect(() => {
    if (floating || assistant.loading) return
    if (!requestedSession) {
      hydratedRouteSession.current = null
      initialSessionPending.current = false
      return
    }
    if (hydratedRouteSession.current === requestedSession) return
    hydratedRouteSession.current = requestedSession
    if (!/^\d+$/.test(requestedSession)) {
      initialSessionPending.current = false
      return
    }
    const sessionId = Number(requestedSession)
    if (sessionId === assistant.activeId) {
      initialSessionPending.current = false
      return
    }

    const loadSession = () => {
      pendingRouteSession.current = requestedSession
      void assistant.selectSession(sessionId).finally(() => {
        if (pendingRouteSession.current === requestedSession) pendingRouteSession.current = null
        if (initialRouteSession.current === requestedSession) initialSessionPending.current = false
      })
    }
    if (draft.trim()) {
      modal.confirm({
        title: '当前草稿尚未发送',
        content: '打开其他会话会清空这段草稿，避免把问题带到另一个审核上下文。',
        okText: '清空并切换', cancelText: '继续编辑',
        onOk: () => {
          resetComposer()
          loadSession()
        },
      })
      return
    }
    resetComposer()
    loadSession()
  }, [floating, requestedSession, assistant.loading, assistant.activeId, assistant.selectSession, draft, modal])

  useEffect(() => {
    if (floating || assistant.loading || assistant.switching) return
    if (pendingRouteSession.current !== null && pendingRouteSession.current === requestedSession) return
    if (initialSessionPending.current && requestedSession === initialRouteSession.current && assistant.activeId === null) return

    const nextQuery = new URLSearchParams(query)
    if (assistant.activeId === null) nextQuery.delete('session_id')
    else nextQuery.set('session_id', String(assistant.activeId))
    if (assistant.taskCode) nextQuery.set('task_code', assistant.taskCode)
    else nextQuery.delete('task_code')
    nextQuery.delete('task')
    if (nextQuery.toString() !== query.toString()) setQuery(nextQuery, { replace: true })
  }, [floating, assistant.activeId, assistant.taskCode, assistant.loading, assistant.switching, query, requestedSession, setQuery])

  useEffect(() => {
    const area = scrollArea.current
    if (area && follow.current) area.scrollTop = assistant.messages.length || assistant.membershipEvents.length || knowledgeHistory.records.length ? area.scrollHeight : 0
  }, [assistant.messages, assistant.membershipEvents, knowledgeHistory.records])

  useEffect(() => {
    if (previousActiveId.current !== null && assistant.activeId === null) {
      setDraft('')
      setMessageMode('问 AI')
    }
    previousActiveId.current = assistant.activeId
  }, [assistant.activeId])

  const submit = (value: string) => {
    if(!value.trim())return
    if (value.trim().length > 8000) {
      assistant.setError('单条消息最多 8000 字，请精简后再发送。')
      return
    }
    follow.current = true
    setShowJumpToLatest(false)
    if (messageMode === '查知识库') {
      void assistant.send(value, () => setDraft(''), {source_policy:'knowledge_only', knowledge_scope:knowledgeScope})
    } else if (messageMode === '发给成员' && assistant.shared) void assistant.discuss(value, () => setDraft(''))
    else void assistant.send(value, () => { setDraft(''); assistant.setSkillId(undefined) })
  }

  const history = <>
    <div className="hy-brand"><span className="hy-logo"><ThunderboltOutlined /></span><div><strong>慧眼助手</strong></div></div>
    <Button block type="primary" icon={<PlusOutlined />} disabled={disabled} onClick={() => changeConversation(() => { assistant.newConversation(); setHistoryOpen(false) })}>新建会话</Button>
    <div className="hy-history-label">最近会话</div>
    {assistant.loading ? <Skeleton active paragraph={{ rows: 4 }} /> : assistant.sessions.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="开始你的第一轮问答" /> : <Conversations
      className="hy-conversations"
      items={assistant.sessions.map((item) => ({ key: String(item.id), label: `${item.shared ? item.can_manage === false ? '受邀协作 · ' : '协作 · ' : ''}${item.title}`, disabled, icon: <HistoryOutlined /> }))}
      activeKey={assistant.activeId === null ? '' : String(assistant.activeId)}
      onActiveChange={(key) => {
        const id = Number(key)
        if (id === assistant.activeId) { setHistoryOpen(false); return }
        changeConversation(() => { void assistant.selectSession(id); setHistoryOpen(false) })
      }}
      menu={(item) => ({
        items: [{ key: 'delete', label: '删除会话', icon: <DeleteOutlined />, danger: true, disabled: disabled || assistant.sessions.find((session) => String(session.id) === item.key)?.can_manage === false }],
        trigger: <Button type="text" size="small" aria-label={`会话操作：${item.label}`} icon={<MoreOutlined />} />,
        onClick: () => modal.confirm({
          title: '删除这段会话？',
          content: '会话及其消息将被永久删除。若删除的是当前会话，未发送的问题和已选 Skill 也会清空。',
          okText: '删除', cancelText: '取消', okButtonProps: { danger: true },
          onOk: async () => {
            const id = Number(item.key)
            const deleted = await assistant.deleteSession(id)
            if (deleted && id === assistant.activeId) {
              setDraft('')
              setMessageMode('问 AI')
              assistant.setSkillId(undefined)
            }
          },
        }),
      })}
    />}
    <div className="hy-service">
      <Badge status={assistant.capabilities?.configured ? 'success' : 'warning'} text={assistant.capabilities?.configured ? '模型服务就绪' : assistant.loading ? '正在检查服务' : '模型服务待检查'} />
      <small>{assistant.capabilities?.model || 'OpenCode Agent Runtime'}</small>
      {(['personal','shared'] as const).map(scope=>{
        const available=scope==='personal'?assistant.capabilities?.personal_rag_available:assistant.capabilities?.shared_rag_available
        const label=scope==='personal'?'个人知识库':'共享知识库'
        return <span key={scope} title="连接状态仅表示服务在线，实际检索以本次返回结果为准"><Badge status={assistant.capabilitiesLoading?'default':available===true?'success':available===false?'warning':'default'} text={label+(assistant.capabilitiesLoading?'检查中':available===true?'已连接':available===false?'暂不可用':'状态待确认')}/></span>
      })}
    </div>
  </>

  return <XProvider>
    <section className={`hy-assistant ${floating?'hy-floating':''}`} aria-label="慧眼助手">
      <aside className="hy-rail">{history}</aside>
      <Drawer title="会话记录" placement="left" open={historyOpen} onClose={() => setHistoryOpen(false)} width={290}><div className="hy-mobile-history">{history}</div></Drawer>
      <main className="hy-main">
        <header className="hy-toolbar">
          <div className="hy-title"><Button className="hy-mobile-button" type="text" aria-label="打开会话记录" icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)} /><strong>{activeSession?.title || '新会话'}</strong><Tag color={assistant.shared ? 'green' : 'blue'}>{assistant.shared ? '协作会话' : assistant.taskCode ? '审核辅助' : '办公助手'}</Tag></div>
          <Space wrap>
            <Select className="hy-task-select" aria-label="关联审核任务" placeholder="关联审核任务（可选）" allowClear showSearch optionFilterProp="label"
              value={assistant.taskCode || undefined} disabled={disabled}
              options={[
                ...(assistant.taskCode && !assistant.tasks.some((task) => task.task_code === assistant.taskCode) ? [{ value: assistant.taskCode, label: assistant.taskCode }] : []),
                ...assistant.tasks.map((task) => ({ value: task.task_code, label: `${task.task_code} · ${task.borrower}` })),
              ]}
              onChange={(value?: string) => {
                if ((value || '') === assistant.taskCode) return
                changeConversation(() => assistant.newConversation(value || ''))
              }} />
            <Button aria-label="业务技能" icon={<ThunderboltOutlined />} onClick={() => setSkillsOpen(true)}>技能库</Button>
            <Button aria-label="知识库" icon={<FileSearchOutlined />} onClick={() => setToolsOpen(true)}>知识库</Button>
            {role === 'reviewer' && <Tooltip title={assistant.activeId||assistant.taskCode ? '搜索专家并邀请加入当前会话' : '可以先浏览专家；关联任务后可邀请'}><Button aria-label="专家库" icon={<TeamOutlined />} disabled={assistant.loading || assistant.switching} loading={assistant.switching} onClick={async () => {if(assistant.activeId===null&&assistant.taskCode&&!await assistant.prepareCollaboration())return;setCollaborationOpen(true)}}>专家库</Button></Tooltip>}
            {floating&&<Button type="text" aria-label="收起慧眼助手" icon={<MinusOutlined/>} onClick={onCollapse}/>}
          </Space>
        </header>

        {activeSession&&<div className="hy-members-strip"><MemberPresence session={activeSession} revision={(assistant.membershipEvents||[]).length} onChanged={assistant.refreshSession}/><span className="hy-muted">{assistant.shared?'成员共享对话和 AI 答复；任务材料按原权限访问':'个人会话'}</span></div>}
        <div className="hy-chat-scroll" ref={scrollArea} onScroll={() => {
          const area = scrollArea.current
          if (area) {
            follow.current = area.scrollHeight - area.scrollTop - area.clientHeight < 100
            setShowJumpToLatest(!follow.current && (assistant.messages.length > 0 || knowledgeHistory.records.length > 0))
          }
        }}>
          <div className="hy-chat-content">
            {assistant.switching ? <Skeleton active paragraph={{ rows: 8 }} /> : <>{assistant.messages.length === 0 && knowledgeHistory.records.length === 0 && <div className="hy-welcome">
              <span className="hy-welcome-logo"><ThunderboltOutlined /></span>
              <h1>把日常工作，<br />交给慧眼一起完成。</h1>
              <p>翻译解释、总结材料、起草邮件。<br />也可以查知识库、选用技能，或关联任务梳理审核依据。</p>
              {assistant.taskCode && <Tag color="blue">当前任务：{assistant.taskCode}</Tag>}
              <div className="hy-suggestions">{suggestions.map((item) => <button key={item.title} disabled={disabled} onClick={() => { setDraft(item.prompt) }}>
                {item.icon}<strong>{item.title}</strong><span>{item.caption}</span>
              </button>)}</div>
            </div>}<div className="hy-messages" role="log" aria-label="聊天记录" aria-live="off">
              {[...assistant.messages.map(message=>({key:'message:'+message.id,at:message.created_at||'',message,event:null})),...(assistant.membershipEvents||[]).map(event=>({key:'event:'+event.id,at:event.created_at,message:null,event}))].sort((a,b)=>a.at.localeCompare(b.at)).map(entry=>entry.event?<div key={entry.key} className="hy-membership-events"><span>{accountDisplayName(entry.event.subject_name)} {entry.event.action==='joined'?'已加入会话':'已移出会话'}</span></div>:entry.message&&((message)=><Bubble key={entry.key}
                className={message.role === 'user' ? 'hy-user-message' : 'hy-assistant-message'}
                placement={message.role === 'user' ? 'end' : 'start'}
                variant={message.role === 'user' ? 'filled' : 'borderless'}
                avatar={{ src:message.role==='user'&&message.author_id?avatarFor(message.author_id):undefined, icon: message.role === 'user' ? <UserOutlined /> : <ThunderboltOutlined />, style: { background: message.role === 'user' ? '#edf1f8' : '#315fc4', color: message.role === 'user' ? '#58657d' : '#fff' } }}
                header={message.role === 'user' ? accountDisplayName(message.author_name || '') || (assistant.shared ? '审核成员' : '你') : '慧眼助手'}
                content={message.role === 'user' ? <div className="hy-user-text">{message.content}</div> : <AssistantReply message={message} />}
              />)(entry.message))}
            </div></>}
            {knowledgeHistory.records.length > 0 && <section className="hy-knowledge-history" aria-label="个人知识库查询记录">
              <div className="hy-knowledge-history-heading"><strong>个人知识库查询记录</strong><Button type="text" size="small" icon={<DeleteOutlined />} onClick={knowledgeHistory.clear}>清空本页记录</Button></div>
              <p className="hy-muted">独立于聊天消息，按账号和任务在此标签页保留；刷新可恢复，关闭后清除，不会发送给协作成员。</p>
              {knowledgeHistory.storageNotice && <Alert type="warning" showIcon message={knowledgeHistory.storageNotice} />}
              {knowledgeHistory.records.map(record => <div key={record.id}><p className="hy-knowledge-record-meta">{ragScopeOptions.find(scope => scope.value === record.scope)?.label} · {new Date(record.at).toLocaleString('zh-CN')}</p><KnowledgeAnswer id={`knowledge-${record.id}`} result={record.result} /></div>)}
            </section>}
          </div>
        </div>

        <div className="hy-composer">
          {showJumpToLatest && <Button className="hy-jump-latest" aria-label="回到最新消息" title="回到最新消息" icon={<DownOutlined />} onClick={() => {
            const area = scrollArea.current
            if (!area) return
            follow.current = true
            area.scrollTop = area.scrollHeight
            setShowJumpToLatest(false)
          }}>回到最新</Button>}

          {assistant.activeRun && !assistant.sending && <Alert type="info" showIcon message="会话中的 AI 正在工作，执行状态会自动同步。" action={activeSession?.can_manage ? <Button size="small" onClick={() => { void collaborationApi.cancel(assistant.activeId!, assistant.activeRun!.id).then(assistant.refreshSession).catch((cause: Error) => assistant.setError(cause.message)) }}>停止运行</Button> : undefined} />}
          {assistant.error && <Alert type="error" showIcon message={assistant.error} closable onClose={() => assistant.setError('')} />}
          {assistant.notice && <Alert type="warning" showIcon message={assistant.notice} />}
          {!assistant.loading && !assistant.capabilities?.configured && <Alert type="warning" showIcon
            message={assistant.capabilities?.message || '暂未确认模型服务状态，请检查后端与 OpenCode runtime。'}
            action={<Button size="small" icon={<ReloadOutlined />} onClick={() => void assistant.refreshCapabilities()}>重新检查</Button>} />}
          {messageMode==='问 AI'&&<ConversationFiles sessionId={assistant.activeId} ensureSession={assistant.prepareWorkspace} disabled={disabled||Boolean(assistant.activeRun)} onUploading={setUploadingAttachment} revision={`${assistant.messages.length}:${assistant.sending}:${assistant.activeRun?.id||''}`}/>}
          <Sender value={draft} onChange={setDraft} onSubmit={uploadingAttachment?undefined:submit} onCancel={assistant.stop}
            loading={assistant.sending} disabled={assistant.loading || assistant.switching || uploadingAttachment}
            placeholder={messageMode === '查知识库' ? '查询你上传的个人资料；查询共享资料请使用「问 AI」…' : assistant.taskCode ? '询问此任务的风险、依据或复核建议…' : '输入问题，或粘贴需要翻译、总结、起草的内容…'}
            autoSize={{ minRows: 2, maxRows: 6 }}
            actions={(_, { components: { SendButton, LoadingButton } }) => assistant.sending
              ? <LoadingButton aria-label="停止接收" title="停止接收" />
              : <SendButton aria-label="发送消息" title={uploadingAttachment?'附件正在上传':waitingForRun ? '请等待当前运行完成，或先停止运行' : '发送消息'} disabled={!draft.trim() || assistant.loading || assistant.switching || waitingForRun || uploadingAttachment} />}
            header={<div className="hy-sender-options"><Segmented size="small" aria-label="消息发送方式" options={assistant.shared?['问 AI','发给成员','查知识库']:['问 AI','查知识库']} value={messageMode} onChange={(value) => setMessageMode(String(value))} disabled={assistant.sending} />{messageMode === '查知识库' && <span className="hy-muted">{assistant.taskCode||assistant.shared?'共享知识库':'个人知识库'} · 仅查本地资料</span>}{messageMode === '查知识库' && <Select aria-label="查询资料范围" size="small" value={knowledgeScope} options={[{value:'all',label:'全部资料'},...ragScopeOptions]} onChange={setKnowledgeScope} disabled={assistant.sending} />}{activeSkill && messageMode==='问 AI' && <span className="hy-selected-skill"><ThunderboltOutlined /> 本轮技能：<Tag closable onClose={() => assistant.setSkillId(undefined)}>{activeSkill.name}</Tag></span>}</div>}
          />
          {messageMode === '查知识库' && <p className="hy-knowledge-query-note">查询个人知识库；结果仅你可见，并在本标签页保留。</p>}
          <div className="hy-composer-footer"><span role="status">{assistant.sending ? '正在处理；离开页面后可在会话记录中恢复，点击停止会取消运行' : waitingForRun ? '正在恢复本轮执行，请等待完成或先停止运行' : 'Enter 发送 · Shift + Enter 换行'}</span><span>审核结论须由有权限人员确认</span></div>
        </div>
      </main>
      <CollaborationPanel open={collaborationOpen} onClose={() => setCollaborationOpen(false)} session={activeSession} onChanged={assistant.refreshSession} context={assistant.messages.slice(-8).map((message) => message.content).join('\n')} />
      <KnowledgeLibrary open={toolsOpen} onClose={() => setToolsOpen(false)} sharedAvailable={assistant.capabilitiesLoading?undefined:assistant.capabilities?.shared_rag_available} onQueryShared={() => {setToolsOpen(false);setMessageMode('问 AI');setDraft('请检索共享知识库，查找以下问题的依据，并注明来源：'+(draft.trim()?'\n'+draft:''))}} />
      <SkillLibraryDrawer
        open={skillsOpen}
        disabled={disabled}
        selectedSkillId={assistant.skillId}
        onClose={() => setSkillsOpen(false)}
        onChoose={(skill) => assistant.setSkillId(skill?.id)}
        onRefreshSkills={assistant.refreshSkills}
      />
    </section>
  </XProvider>
}
