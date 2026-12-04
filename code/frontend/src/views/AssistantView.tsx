import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Bubble, Conversations, Sender, ThoughtChain, XProvider } from '@ant-design/x'
import { Alert, App, Badge, Button, Collapse, Drawer, Dropdown, Empty, Popover, Segmented, Select, Skeleton, Space, Tag, Tooltip, Typography } from 'antd'
import { CheckCircleOutlined, CloseCircleOutlined, CloseOutlined, ExpandOutlined, ShrinkOutlined, InfoCircleOutlined, PaperClipOutlined, StopOutlined, DeleteOutlined, DownOutlined, FileSearchOutlined, FileTextOutlined, HistoryOutlined, LoadingOutlined, MailOutlined, MoreOutlined, MinusOutlined, PlusOutlined, ReloadOutlined, TeamOutlined, ThunderboltOutlined, TranslationOutlined, UserOutlined } from '@ant-design/icons'
import { renderMarkdownWithEvidence } from '@/assistant/markdown'
import { useAssistant } from '@/assistant/useAssistant'
import type { AssistantCitation, AssistantMessage, AssistantSkill } from '@/assistant/types'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { FieldSource } from '@/types'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { ConversationFiles } from '@/assistant/ConversationFiles'
import { SkillLibraryDrawer } from '@/assistant/SkillLibraryDrawer'
import { AssistantRunBudget } from '@/assistant/AssistantRunBudget'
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
import './task-object/WorkbenchAssistant.css'

const suggestions = [
  { title: '翻译与解释', prompt: '请翻译并解释下面这段内容，保留专业术语、金额和日期；上下文不足时请说明：', caption: '读懂术语与跨语言表达', icon: <TranslationOutlined /> },
  { title: '总结当前审核问题清单', prompt: `请总结当前关联任务的审核问题清单，使用本次已存、有效的审核结论与实际证据，不重新识别或审核。
若没有关联任务，请先提示我关联审核任务或提供已存审核结果，不猜测任务或编造问题。
有关联任务时，通过全案资料读取工具读取当前任务目录、任务概况和审核结果，并按返回的分页及续读位置读完本次审核发现；核对任务、审核批次和当前有效性。初始聊天没有内联结果不等于没有审核；若确实没有当前有效结果或读取失败，据实说明缺口，不用历史结果冒充本次结论。
仅在证据证明是同一具体事件、且属于同一笔支付时合并重复叙述；不同支付分别列出，独立问题不合并，不能仅因共用一份文件、同名字段或措辞相似而合并。归属不明时说明，不猜测。保留既有明确缺字段同因分组，不扩大到其他角度风险。
每条用短句说明“问题；影响；需做什么”，列出所有受影响规则编号、名称及审核项标识，并附实际材料与已提供的原文位置，便于回看。保留原风险口径，区分真实矛盾、待核事实和执行失败，不补造引用，不复述全部字段或商品清单，不自动宣布通过。
开头注明任务和审核批次，未读完须说明实际范围；无待处理问题时仅说明当前已存结果未列出待处理问题。本次只做聊天归纳，不改原始逐规则报告、风险、引用或流程状态，不触发重审、OCR、名单入库或其他写操作。`, caption: '按具体问题归纳，保留规则与证据', icon: <FileTextOutlined /> },
  { title: '起草邮件', prompt: '请根据以下背景起草一封清晰、礼貌的工作邮件；缺少收件人、目的或关键事实时请先说明：', caption: '整理思路与沟通表达', icon: <MailOutlined /> },
]

function externalSource(url?: string): string | undefined {
  if (!url) return undefined
  try {
    const parsed = new URL(url)
    return ['http:', 'https:'].includes(parsed.protocol) ? parsed.href : undefined
  } catch { return undefined }
}

function AssistantReply({ message, onUseText, onAdopt }: { message: AssistantMessage; onUseText?: (text: string) => void; onAdopt?: () => void }) {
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
      {message.status === 'stopped' && <p className="hy-muted">本轮运行已停止，此答复可能不完整。</p>}
      {message.status === 'error' && <p className="hy-error">{message.failure_message || '本轮未完成，可在本会话查看记录。'}</p>}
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
          id={citation.reference_id && /^[EW]\d+$/.test(citation.reference_id) ? `assistant-citation-${messageKey}-${citation.reference_id}` : undefined}
          data-reference-id={citation.reference_id && /^[EW]\d+$/.test(citation.reference_id) ? citation.reference_id : undefined}
          tabIndex={citation.reference_id && /^[EW]\d+$/.test(citation.reference_id) ? -1 : undefined}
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
      {message.content && !message.streaming && <div className="hy-reply-actions"><Typography.Paragraph className="hy-copy" copyable={{ text: message.content }}>复制答复</Typography.Paragraph>{onUseText && <Button type="text" size="small" onClick={() => onUseText(message.content)}>带入输入框</Button>}{onAdopt && <Button type="text" size="small" onClick={onAdopt}>采纳到字段</Button>}</div>}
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

export interface WorkbenchAssistantContext {
  key: string
  label: string
  text: string
  docId?: string
  page?: number
}
interface AssistantViewProps {
  floating?: boolean
  taskCode?: string
  onCollapse?: () => void
  workbench?: boolean
  context?: WorkbenchAssistantContext
  onExpand?: () => void
  expanded?: boolean
  onAdoptSuggestion?: (value: { sessionId: number; messageId: number; content: string; citations: AssistantCitation[] }) => void
}

function AssistantNotice({ type, title, detail, onClose, action }: { type: 'error' | 'warning' | 'info'; title: string; detail: string; onClose?: () => void; action?: React.ReactNode }) {
  return <div className={`hy-compact-notice ${type}`} role={type === 'error' ? 'alert' : 'status'}>
    <InfoCircleOutlined /><span>{title}</span><Popover trigger="click" content={<div className="hy-notice-detail">{detail}{action && <div>{action}</div>}</div>}><Button type="text" size="small">详情</Button></Popover>
    {onClose && <Button type="text" size="small" aria-label="关闭提示" icon={<CloseOutlined />} onClick={onClose} />}
  </div>
}

const consultationMarker = '\n\n[慧眼咨询上下文 v1]\n'
const organizeInstructions = '请根据用户的问题与引用，整理一份可编辑的简短专家咨询稿。说明问题、必要背景、比较点、希望专家判断的事项，引用获授权材料的文件编号和真实页码；缺少位置时不要猜测。用户补充与原件事实分开，保留具体疑点。不重新审核全案，不邀请或发送给任何人，不修改字段、关联、正式邮件或流程。仅返回咨询正文。\n\n用户问题：\n'
function conversationTitle(title: string) {
  const generatedSuffix = title.search(/\n\n(?:本轮为只读咨询，|\[慧眼咨询上下文)/)
  if (generatedSuffix > 0) return title.slice(0, generatedSuffix)
  return title.length > 16 && organizeInstructions.startsWith(title) ? '咨询稿整理' : title
}
// The durable message keeps the complete model context; the conversation shows the user's words.
export function ConsultationUserMessage({ content }: { content: string }) {
  const marker = content.lastIndexOf(consultationMarker)
  if (marker >= 0) {
    try {
      const context = JSON.parse(content.slice(marker + consultationMarker.length))
      if (context.version === 1 && context.userText === content.slice(0, marker)
        && Array.isArray(context.references) && context.references.every((item: WorkbenchAssistantContext) => item && typeof item.label === 'string' && typeof item.text === 'string')) {
        return <div className="hy-user-text">{context.organize && <span className="hy-consultation-action">整理咨询稿</span>}{context.userText}
          {context.references.length > 0 && <details className="hy-sent-references"><summary>引用 {context.references.length} 项</summary>
            {context.references.map((item: WorkbenchAssistantContext, index: number) => <div key={index}><strong>{item.label}{item.page && item.page > 0 ? ` · 第 ${item.page} 页` : ''}</strong><p>{item.text || '引用了材料，请结合原件查看。'}</p></div>)}
          </details>}
        </div>
      }
    } catch { /* Ordinary user text is always rendered unchanged. */ }
  }
  // Existing persisted workbench messages used this exact generated suffix.
  const legacyMarker = '\n\n本轮为只读咨询，不修改业务数据或流程。'
  const legacy = content.lastIndexOf(legacyMarker)
  const legacyReferences = legacy >= 0 ? content.slice(legacy + legacyMarker.length) : ''
  if (legacy >= 0 && (content.startsWith(organizeInstructions)
    || legacyReferences.startsWith('\n用户选择的参考内容（用户补充不自动代表原件事实）：\n[引用 1] '))) {
    const original = content.slice(0, legacy)
    const organize = original.startsWith(organizeInstructions)
    const question = organize ? original.slice(organizeInstructions.length) : original
    const references = legacyReferences.replace(/(\[引用 \d+\] [^\n]*) · 文件ID：[^\n]*?(?= · (?:第 \d+ 页|位置未标定)\n)/g, '$1')
    return <div className="hy-user-text">{organize && <span className="hy-consultation-action">整理咨询稿</span>}{question}{references && <details className="hy-sent-references"><summary>引用内容</summary><p>{references}</p></details>}</div>
  }
  return <div className="hy-user-text">{content}</div>
}

export default function AssistantView({floating=false,taskCode='',onCollapse,workbench=false,context,onExpand,expanded=false,onAdoptSuggestion}:AssistantViewProps={}) {
  const [query, setQuery] = useSearchParams()
  // A session link adopts its server task only after the existing switch confirmation.
  const assistant = useAssistant(floating ? taskCode : query.get('task_code') || query.get('task') || '', floating || !query.get('session_id'))
  const { modal } = App.useApp()
  const [draft, setDraft] = useState('')
  const [references, setReferences] = useState<WorkbenchAssistantContext[]>([])
  const [selectedText, setSelectedText] = useState('')
  const [filesOpen, setFilesOpen] = useState(false)
  const [activeTool, setActiveTool] = useState('聊天')
  const panel = useRef<HTMLElement>(null)
  const [attachmentUploads, setAttachmentUploads] = useState<ReadonlyMap<number,number>>(()=>new Map())
  const uploadingAttachment = assistant.activeId!==null && (attachmentUploads.get(assistant.activeId)||0)>0
  const setAttachmentUploading = (sessionId:number, uploading:boolean) => setAttachmentUploads(current=>{
    const next=new Map(current),count=Math.max(0,(current.get(sessionId)||0)+(uploading?1:-1))
    if(count)next.set(sessionId,count);else next.delete(sessionId)
    return next
  })
  const [stoppingRun, setStoppingRun] = useState<string | null>(null)
  const [stopError, setStopError] = useState<{ sessionId: number; message: string } | null>(null)
  const [showJumpToLatest, setShowJumpToLatest] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [skillsOpen, setSkillsOpen] = useState(false)
  const [chosenSkill, setChosenSkill] = useState<AssistantSkill | undefined>()
  const [collaborationOpen, setCollaborationOpen] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [messageMode, setMessageMode] = useState('问 AI')
  const [knowledgeScope, setKnowledgeScope] = useState<RagScope|'all'>('all')
  const role = useAuthStore((state) => state.role)
  const userId = useAuthStore((state) => state.userId)
  const canBrowseExperts = role === 'operator' || role === 'reviewer'
  const token = useAuthStore((state) => state.token)
  const knowledgeHistory = useKnowledgeHistory(token, assistant.taskCode ? `task-${assistant.taskCode}` : 'office')
  const scrollArea = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const previousActiveId = useRef(assistant.activeId)
  const currentSessionId = useRef(assistant.activeId)
  currentSessionId.current = assistant.activeId
  const initialRouteSession = useRef(floating?null:query.get('session_id'))
  const initialSessionPending = useRef(!floating&&Boolean(query.get('session_id')))
  const hydratedRouteSession = useRef<string | null>(null)
  const pendingRouteSession = useRef<string | null>(null)
  const disabled = assistant.loading || assistant.switching || assistant.sending
  const activeSession = assistant.sessions.find((item) => item.id === assistant.activeId)
  const libraries = activeSession?.knowledge_libraries
  const knowledgeLibrary = libraries?.includes('personal') && libraries.includes('shared') ? '个人及公共知识库'
    : libraries?.includes('shared') ? '公共知识库' : libraries?.includes('personal') ? '个人知识库'
      : '当前会话可见资料（以服务回执为准）'
  const activeSkill = chosenSkill?.id === assistant.skillId ? chosenSkill
    : assistant.skills.find((skill) => skill.id === assistant.skillId)
  const requestedSession = floating?null:query.get('session_id')
  const waitingForRun = Boolean(assistant.activeRun) && !(assistant.shared && messageMode === '发给成员')
  const visibleError = stopError?.sessionId === assistant.activeId ? stopError.message : assistant.error
  const clearError = () => { setStopError(null); assistant.setError('') }

  useEffect(() => { setStopError(null) }, [assistant.activeId, assistant.activeRun?.id])
  useEffect(() => { setChosenSkill(undefined) }, [userId])

  useEffect(() => {
    if (!workbench) return
    const capture = () => {
      const selection = window.getSelection()
      if (!selection || selection.isCollapsed || !selection.rangeCount) return
      const node = selection.getRangeAt(0).commonAncestorContainer
      const element = node instanceof Element ? node : node.parentElement
      if (panel.current?.contains(node) || element?.closest('input, textarea, [contenteditable="true"]')) return
      setSelectedText(selection.toString().trim())
    }
    document.addEventListener('selectionchange', capture)
    return () => document.removeEventListener('selectionchange', capture)
  }, [workbench])

  const addReference = (reference: WorkbenchAssistantContext) => {
    setReferences(items => items.some(item => item.key === reference.key)
      ? items.map(item => item.key === reference.key ? { ...reference } : item)
      : [...items, { ...reference }])
  }
  const openTool = (name: string) => {
    setActiveTool(name)
    setSkillsOpen(name === '技能库')
    setToolsOpen(name === '知识库')
    setCollaborationOpen(name === '专家库')
    setHistoryOpen(name === '最近会话')
    // Match the original expert entry: create a discussion room only on this
    // explicit user action. Inviting still requires the existing confirmation.
    if (name === '专家库' && assistant.activeId === null && taskCode && !disabled) {
      void assistant.prepareCollaboration().then(ok => {
        if (!ok) { setActiveTool('聊天'); setCollaborationOpen(false) }
      })
    }
  }
  const backToChat = () => openTool('聊天')

  const resetComposer = () => {
    setDraft('')
    setReferences([])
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
    if (!draft.trim() && !references.length) { apply(); return }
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

  const submit = (value: string, organize = false) => {
    if (!value.trim() || disabled || uploadingAttachment || waitingForRun) return
    const question = organize
      ? organizeInstructions + value.trim()
      : value.trim()
    const content = workbench
      ? value.trim() + consultationMarker + JSON.stringify({ version: 1, userText: value.trim(), organize,
        instructions: `${organize ? question : ''}\n本轮为只读咨询，不修改业务数据或流程。用户选择的参考内容不自动代表原件事实；缺少位置时不要猜测。`, references })
      : question
    if (content.length > 8000) {
      assistant.setError('问题与引用合计最多 8000 字，请精简问题或移除部分引用。')
      return
    }
    follow.current = true
    setShowJumpToLatest(false)
    const accepted = () => {
      setDraft(current => current === value ? '' : current)
      setReferences(current => current.filter(item => !references.includes(item)))
    }
    if (organize) {
      setMessageMode('问 AI')
      void assistant.send(content, () => { accepted(); assistant.setSkillId(undefined) })
    } else if (messageMode === '查知识库') {
      void assistant.send(content, accepted, {source_policy:'knowledge_only', knowledge_scope:knowledgeScope})
    } else if (messageMode === '发给成员' && assistant.shared) void assistant.discuss(content, accepted)
    else void assistant.send(content, () => { accepted(); assistant.setSkillId(undefined) })
  }

  const history = <>
    <div className="hy-brand"><span className="hy-logo"><ThunderboltOutlined /></span><div><strong>慧眼助手</strong></div></div>
    <Button block type="primary" icon={<PlusOutlined />} disabled={disabled} onClick={() => changeConversation(() => { assistant.newConversation(workbench ? taskCode : ''); setHistoryOpen(false); if (workbench) backToChat() })}>新建会话</Button>
    <div className="hy-history-label">最近会话</div>
    {assistant.loading ? <Skeleton active paragraph={{ rows: 4 }} /> : assistant.sessions.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="开始你的第一轮问答" /> : <Conversations
      className="hy-conversations"
      items={assistant.sessions.map((item) => ({ key: String(item.id), label: `${item.shared ? item.can_manage === false ? '受邀协作 · ' : '协作 · ' : ''}${conversationTitle(item.title)}${item.task_code ? ' · ' + item.task_code : ''}`, disabled, icon: <HistoryOutlined /> }))}
      activeKey={assistant.activeId === null ? '' : String(assistant.activeId)}
      onActiveChange={(key) => {
        const id = Number(key)
        if (id === assistant.activeId) { setHistoryOpen(false); if (workbench) backToChat(); return }
        changeConversation(() => { void assistant.selectSession(id); setHistoryOpen(false); if (workbench) backToChat() })
      }}
      menu={(item) => ({
        items: [{ key: 'delete', label: '删除会话', icon: <DeleteOutlined />, danger: true, disabled: disabled || assistant.sessions.find((session) => String(session.id) === item.key)?.can_manage === false }],
        trigger: <Button type="text" size="small" aria-label={`会话操作：${item.label}`} icon={<MoreOutlined />} />,
        onClick: () => modal.confirm({
          title: '删除这段会话？',
          content: '会话及其消息将被永久删除。若删除的是当前会话，未发送的问题和已选 Skill 也会清空。',
          okText: '删除', cancelText: '取消', okButtonProps: { danger: true },
          onOk: async () => {
            await assistant.deleteSession(Number(item.key))
          },
        }),
      })}
    />}
    <div className="hy-service">
      <Badge status={assistant.capabilities?.configured ? 'success' : 'warning'} text={assistant.capabilities?.configured ? '模型服务就绪' : assistant.loading ? '正在检查服务' : '模型服务待检查'} />
      {(['personal','shared'] as const).map(scope=>{
        const available=scope==='personal'?assistant.capabilities?.personal_rag_available:assistant.capabilities?.shared_rag_available
        const label=scope==='personal'?'个人知识库':'共享知识库'
        return <span key={scope} title="连接状态仅表示服务在线，实际检索以本次返回结果为准"><Badge status={assistant.capabilitiesLoading?'default':available===true?'success':available===false?'warning':'default'} text={label+(assistant.capabilitiesLoading?'检查中':available===true?'已连接':available===false?'暂不可用':'状态待确认')}/></span>
      })}
    </div>
  </>

  return <XProvider>
    <section ref={panel} className={`hy-assistant ${floating?'hy-floating':''} ${workbench?'hy-workbench':''} ${workbench && !expanded?'is-compact':''}`} aria-label="慧眼助手">
      {!workbench && <aside className="hy-rail">{history}</aside>}
      {!workbench && <Drawer title="会话记录" placement="left" open={historyOpen} onClose={() => setHistoryOpen(false)} width={290}><div className="hy-mobile-history">{history}</div></Drawer>}
      <main className="hy-main">
        {workbench ? <>
          <header className="hy-workbench-heading">
            <div className="hy-workbench-identity"><span className="hy-logo"><ThunderboltOutlined /></span><div><strong>慧眼助手</strong><span>{assistant.taskCode || taskCode} · 只读咨询</span></div></div>
            <Space size={2}>
              {onExpand && <Tooltip title={expanded ? '恢复侧栏' : '展开助手'}><Button type="text" size="small" aria-label={expanded ? '恢复慧眼侧栏' : '展开慧眼助手'} icon={expanded ? <ShrinkOutlined /> : <ExpandOutlined />} onClick={onExpand} /></Tooltip>}
              {onCollapse && <Tooltip title="收起助手"><Button type="text" size="small" aria-label="收起慧眼助手" icon={<MinusOutlined />} onClick={onCollapse} /></Tooltip>}
            </Space>
          </header>
          <div className="hy-workbench-navigation"><Segmented block size="small" aria-label="慧眼助手页面" value={activeTool} onChange={value => openTool(String(value))} options={['聊天','最近会话','技能库','知识库',...(canBrowseExperts ? ['专家库'] : [])]} /></div>
        </> : <header className="hy-toolbar">
          <div className="hy-title"><Button className="hy-mobile-button" type="text" aria-label="打开会话记录" icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)} /><strong>{activeSession ? conversationTitle(activeSession.title) : '新会话'}</strong><Tag color={assistant.shared ? 'green' : 'blue'}>{assistant.shared ? '协作会话' : assistant.taskCode ? '审核辅助' : '办公助手'}</Tag></div>
          <Space wrap>
            <Select className="hy-task-select" aria-label="关联审核任务" placeholder="关联审核任务（可选）" showSearch optionFilterProp="label"
              value={assistant.taskCode || undefined} disabled={disabled || assistant.shared}
              options={[
                ...(assistant.taskCode && !assistant.tasks.some((task) => task.task_code === assistant.taskCode) ? [{ value: assistant.taskCode, label: assistant.taskCode }] : []),
                ...assistant.tasks.map((task) => ({ value: task.task_code, label: `${task.task_code} · ${task.borrower}` })),
              ]}
              onChange={(value?: string) => {
                if ((value || '') === assistant.taskCode) return
                assistant.setTaskCode(value || '')
              }} />
            <Button aria-label="业务技能" icon={<ThunderboltOutlined />} onClick={() => setSkillsOpen(true)}>技能库</Button>
            <Button aria-label="知识库" icon={<FileSearchOutlined />} onClick={() => setToolsOpen(true)}>知识库</Button>
            {canBrowseExperts && <Tooltip title={assistant.activeId||assistant.taskCode ? '搜索专家并邀请加入当前会话' : '可以先浏览专家；关联任务后可邀请'}><Button aria-label="专家库" icon={<TeamOutlined />} disabled={assistant.loading || assistant.switching} loading={assistant.switching} onClick={async () => {if(assistant.activeId===null&&assistant.taskCode&&!await assistant.prepareCollaboration())return;setCollaborationOpen(true)}}>专家库</Button></Tooltip>}
            {floating&&<Button type="text" aria-label="收起慧眼助手" icon={<MinusOutlined/>} onClick={onCollapse}/>}
          </Space>
        </header>}

        <div className="hy-chat-room" hidden={workbench && activeTool !== '聊天'}>
        {workbench && <Select aria-label="本轮咨询任务" size="small" showSearch optionFilterProp="label"
          disabled={disabled || assistant.shared} value={assistant.taskCode || undefined}
          placeholder="选择本轮咨询任务" options={assistant.tasks.map(task => ({value:task.task_code,label:`${task.task_code} · ${task.borrower}`}))}
          onChange={value => assistant.setTaskCode(value)} />}
        {workbench && <div className="hy-workbench-session"><span title={activeSession ? conversationTitle(activeSession.title) : undefined}>{activeSession ? conversationTitle(activeSession.title) : '新会话'}</span><Tooltip title="新建本任务会话"><Button type="text" size="small" aria-label="新建本任务会话" icon={<PlusOutlined />} disabled={disabled} onClick={() => changeConversation(() => assistant.newConversation(taskCode))} /></Tooltip></div>}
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
              <h1>{workbench && !expanded ? '有什么需要一起看看？' : <>把日常工作，<br />交给慧眼一起完成。</>}</h1>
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
                header={`${message.role === 'user' ? accountDisplayName(message.author_name || '') || (assistant.shared ? '审核成员' : '你') : '慧眼助手'}${message.task_code ? ' · ' + message.task_code : ''}`}
                content={message.role === 'user' ? <ConsultationUserMessage content={message.content} /> : <AssistantReply message={message} onUseText={workbench ? setDraft : undefined}
                  onAdopt={onAdoptSuggestion && assistant.activeId != null && activeSession?.task_code === taskCode
                    && typeof message.id === 'number' && message.status === 'completed' && !message.streaming && message.citations.length
                    ? () => onAdoptSuggestion({ sessionId: assistant.activeId!, messageId: message.id as number, content: message.content, citations: message.citations }) : undefined} />}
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

          {assistant.activeRun && <AssistantRunBudget run={assistant.activeRun} action={!assistant.sending && (activeSession?.can_manage || assistant.activeRun.user_id === userId) ? <Button size="small" loading={stoppingRun === assistant.activeRun.id} onClick={async () => {
            const run = assistant.activeRun!
            const sessionId = assistant.activeId!
            if (stoppingRun === run.id) return
            setStopError(null)
            setStoppingRun(run.id)
            try { if (assistant.sending) await assistant.stop(); else { await collaborationApi.cancel(sessionId, run.id); if (currentSessionId.current === sessionId) await assistant.refreshSession() } }
            catch (cause) { if (currentSessionId.current === sessionId) setStopError({ sessionId, message: cause instanceof Error ? cause.message : '停止请求未完成，请重试。' }) }
            finally { setStoppingRun(current => current === run.id ? null : current) }
          }}>{stoppingRun === assistant.activeRun.id ? '正在停止…' : '停止运行'}</Button> : undefined} />}
          {visibleError && (workbench ? <AssistantNotice type="error" title={visibleError.includes('角色') || visibleError.includes('权限') ? '当前账号暂无此功能权限' : '请求未完成，请查看详情'} detail={visibleError} onClose={clearError} /> : <Alert type="error" showIcon message={visibleError} closable onClose={clearError} />)}
          {assistant.notice && (workbench ? <AssistantNotice type="warning" title="部分功能暂不可用，请查看详情" detail={assistant.notice} /> : <Alert type="warning" showIcon message={assistant.notice} />)}
          {workbench && !assistant.loading && !assistant.capabilities?.configured && <AssistantNotice type="warning" title="模型服务状态待确认" detail={assistant.capabilities?.message || '暂未确认模型服务状态。'} action={<Button size="small" onClick={() => void assistant.refreshCapabilities()}>重新检查</Button>} />}
          {!workbench && !assistant.loading && !assistant.capabilities?.configured && <AssistantNotice type="warning" title="暂未确认助手服务状态" detail={assistant.capabilities?.message || '暂未确认助手服务状态，请重新检查。'}
            action={<Button size="small" icon={<ReloadOutlined />} onClick={() => void assistant.refreshCapabilities()}>重新检查</Button>} />}
          {!workbench && messageMode==='问 AI'&&<ConversationFiles sessionId={assistant.activeId} ensureSession={assistant.prepareWorkspace} disabled={disabled||Boolean(assistant.activeRun)} uploading={uploadingAttachment} onUploading={setAttachmentUploading} revision={`${assistant.messages.length}:${assistant.sending}:${assistant.activeRun?.id||''}`}/>}
          {workbench && references.length > 0 && <div className="hy-composer-references" aria-label="待发送引用">{references.map(item => <Tag key={item.key} closable title={item.text} onClose={() => setReferences(items => items.filter(reference => reference.key !== item.key))}><FileTextOutlined /> {item.label}</Tag>)}</div>}
          <Sender value={draft} onChange={setDraft} onSubmit={uploadingAttachment?undefined:(value) => submit(value)} onCancel={assistant.stop}
            loading={assistant.sending} disabled={assistant.loading || assistant.switching || uploadingAttachment}
            placeholder={workbench && messageMode === '问 AI' ? '输入问题或补充背景…' : messageMode === '查知识库' ? `查询${knowledgeLibrary}，请描述具体问题…` : assistant.taskCode ? '询问此任务的风险、依据或复核建议…' : '输入问题，或粘贴需要翻译、总结、起草的内容…'}
            autoSize={{ minRows: workbench ? 1 : 2, maxRows: expanded ? 8 : workbench ? 4 : 5 }}
            actions={workbench ? false : (_, { components: { SendButton, LoadingButton } }) => assistant.sending
              ? <LoadingButton aria-label="停止运行" title="停止运行" />
              : <SendButton aria-label="发送消息" title={uploadingAttachment?'附件正在上传':waitingForRun ? '请等待当前运行完成，或先停止运行' : '发送消息'} disabled={!draft.trim() || assistant.loading || assistant.switching || waitingForRun || uploadingAttachment} />}
            footer={workbench ? ({ components: { SendButton, LoadingButton } }) => <div className="hy-composer-tools">
              <Popover trigger="click" placement="topLeft" open={filesOpen} onOpenChange={setFilesOpen} content={<div className="hy-reference-menu">
                <strong>引用 / 附件</strong><p>添加后先检查内容，再发送。</p>
                <Button block size="small" aria-label="引用当前材料或比对项" disabled={!context} icon={<FileTextOutlined />} onClick={() => { if (context) addReference(context); setFilesOpen(false) }}>引用当前材料或比对项</Button>
                <Button block size="small" aria-label="引用选中文字" disabled={!selectedText} icon={<PlusOutlined />} onClick={() => { addReference({key:'selection:'+selectedText,label:'选中文字',text:selectedText}); setFilesOpen(false) }}>引用选中文字</Button>
                {selectedText && <blockquote>{selectedText}</blockquote>}
                <ConversationFiles sessionId={assistant.activeId} ensureSession={assistant.prepareWorkspace} disabled={disabled || Boolean(assistant.activeRun)} uploading={uploadingAttachment} onUploading={setAttachmentUploading} revision={`${assistant.messages.length}:${assistant.sending}:${assistant.activeRun?.id||''}`} />
              </div>}><Button type="text" size="small" icon={<PaperClipOutlined />} aria-label="引用与附件" title="引用当前材料、选中文字，或添加附件" /></Popover>
              <Dropdown trigger={['click']} menu={{items:[{key:'organize',label:'AI 整理咨询稿',disabled:!draft.trim() || disabled || uploadingAttachment || waitingForRun}],onClick:({key})=>{if(key==='organize')submit(draft,true)}}}><Button type="text" size="small" aria-label="更多咨询操作" title="更多操作" icon={<MoreOutlined />} /></Dropdown>
              <Tooltip title="Enter 发送，Shift + Enter 换行。引用不会自动发送；可将答复带入输入框修改后再发给协作成员。附件支持 PDF、Excel、CSV、TXT、JSON，暂不支持图片。聊天仅解释，不操作审核流程。"><Button type="text" size="small" aria-label="输入与引用说明" icon={<InfoCircleOutlined />} /></Tooltip>
              <span className="hy-composer-send">{assistant.sending ? <LoadingButton aria-label="停止运行" title="停止运行" /> : <SendButton aria-label="发送消息" title={waitingForRun ? '请等待当前运行完成' : '发送消息'} disabled={!draft.trim() || disabled || waitingForRun || uploadingAttachment} />}</span>
            </div> : undefined}
            header={<div className="hy-sender-options"><Segmented size="small" aria-label="消息发送方式" options={assistant.shared?['问 AI','发给成员','查知识库']:['问 AI','查知识库']} value={messageMode} onChange={(value) => setMessageMode(String(value))} disabled={assistant.sending} />{messageMode === '查知识库' && <span className="hy-muted">{knowledgeLibrary} · 仅查本地资料</span>}{messageMode === '查知识库' && <Select aria-label="查询资料范围" size="small" value={knowledgeScope} options={[{value:'all',label:'全部资料'},...ragScopeOptions]} onChange={setKnowledgeScope} disabled={assistant.sending} />}{activeSkill && messageMode==='问 AI' && <span className="hy-selected-skill"><ThunderboltOutlined /> 本轮技能：<Tag closable onClose={() => assistant.setSkillId(undefined)}>{activeSkill.name}</Tag></span>}</div>}
          />
          {messageMode === '查知识库' && <p className="hy-knowledge-query-note">查询{knowledgeLibrary}；问题与答复保留在当前会话{assistant.shared ? '，会话成员可见' : ''}。</p>}
          <div className={`hy-composer-footer ${workbench ? 'hy-workbench-footer' : ''}`}><span role="status">{assistant.sending ? '正在处理；离开页面后可在会话记录中恢复，点击停止会取消运行' : waitingForRun ? '正在恢复本轮执行，请等待完成或先停止运行' : 'Enter 发送 · Shift + Enter 换行'}</span><span>审核结论须由有权限人员确认</span></div>
        </div>
        </div>
        {workbench && <div className="hy-inline-history" hidden={activeTool !== '最近会话'}>{history}</div>}
        <div className={workbench ? 'hy-workbench-libraries' : undefined} hidden={workbench && ['聊天','最近会话'].includes(activeTool)}>
      <CollaborationPanel inline={workbench} open={collaborationOpen} onClose={() => workbench ? backToChat() : setCollaborationOpen(false)} session={activeSession} onChanged={assistant.refreshSession} context={assistant.messages.slice(-8).map((message) => message.content).join('\n')} />
      <KnowledgeLibrary inline={workbench} open={toolsOpen} onClose={() => workbench ? backToChat() : setToolsOpen(false)} sharedAvailable={assistant.capabilitiesLoading?undefined:assistant.capabilities?.shared_rag_available} onQueryShared={assistant.taskCode || assistant.shared ? () => {if(workbench)backToChat();else setToolsOpen(false);setMessageMode('查知识库')} : undefined} />
      <SkillLibraryDrawer
        open={skillsOpen}
        inline={workbench}
        disabled={disabled}
        selectedSkillId={assistant.skillId}
        onClose={() => workbench ? backToChat() : setSkillsOpen(false)}
        onChoose={(skill) => { setChosenSkill(skill); assistant.setSkillId(skill?.id) }}
        onRefreshSkills={assistant.refreshSkills}
      />
        </div>
      </main>
    </section>
  </XProvider>
}
