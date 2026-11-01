import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Bubble, Conversations, Sender, ThoughtChain, XProvider } from '@ant-design/x'
import { Alert, App, Badge, Button, Collapse, Drawer, Empty, List, Modal, Progress, Segmented, Select, Skeleton, Space, Tabs, Tag, Tooltip, Typography, Upload } from 'antd'
import { CheckCircleOutlined, DeleteOutlined, DownOutlined, FileSearchOutlined, HistoryOutlined, LoadingOutlined, MoreOutlined, PlusOutlined, ReloadOutlined, RobotOutlined, SafetyCertificateOutlined, ThunderboltOutlined, UploadOutlined, UserOutlined } from '@ant-design/icons'
import { renderMarkdownWithEvidence } from '@/assistant/markdown'
import { useAssistant } from '@/assistant/useAssistant'
import type { AssistantCitation, AssistantMessage } from '@/assistant/types'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { FieldSource } from '@/types'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { ConversationFiles } from '@/assistant/ConversationFiles'
import { SkillLibraryDrawer } from '@/assistant/SkillLibraryDrawer'
import { collaborationApi } from '@/assistant/collaboration'
import { ragApi, type RagScope } from '@/assistant/ragApi'
import { useAuthStore } from '@/stores/auth'
import './AssistantView.css'

const suggestions = [
  { title: '梳理任务风险', prompt: '请基于当前任务材料和规则结果，梳理主要风险与人工复核点。', caption: '从材料和规则中找到关注点', icon: <SafetyCertificateOutlined /> },
  { title: '解释审核规则', prompt: '请解释当前任务中不通过或需人工处置的规则，列出依据和下一步建议。', caption: '把规则依据转成可执行建议', icon: <ThunderboltOutlined /> },
  { title: '了解助手能力', prompt: '用两句话说明慧眼助手能做什么，并强调审核结论必须由有权限人员确认。', caption: '了解如何配合人工完成审核', icon: <RobotOutlined /> },
]

type RagDocState = 'processing' | 'ready' | 'review'
type RagDoc = { id: string; name: string; state: RagDocState; stage: number; reason?: string }
const ragStages = ['文件已接收', '正在提取原文', '正在切分片段', '正在生成向量', '正在提交索引', '已可检索']
const ragScopeOptions: Array<{ value: RagScope; label: string }> = [
  { value: 'law', label: '法规与政策' },
  { value: 'business_rules', label: '业务规则' },
  { value: 'project_design', label: '项目方案' },
]
const stageIndex: Record<string, number> = { received: 0, parsing: 1, splitting: 2, embedding: 3, indexing: 4, ready: 5 }
const mapRagDoc = (item: Record<string, unknown>): RagDoc => {
  const rawState = String(item.state || item.ingestion_status || 'processing')
  const state: RagDocState = rawState === 'ready' || rawState === 'complete' ? 'ready' : rawState === 'quality_review' || rawState === 'quality_rejected' || rawState === 'review' ? 'review' : 'processing'
  const rawStage = String(item.stage || '')
  return { id: String(item.id), name: String(item.name || item.filename || item.id), state, stage: typeof item.stage === 'number' ? item.stage : stageIndex[rawStage] ?? 0, reason: typeof item.error === 'string' ? item.error : undefined }
}

function ReviewModal({ doc, onClose }: { doc: RagDoc; onClose: () => void }) {
  const [mode, setMode] = useState<'pending' | 'full'>('pending')
  const [content, setContent] = useState<{ pages?: Array<{ page?: number; text?: string }> } | null>(null)
  const [quality, setQuality] = useState<{ pages?: Array<{ page?: number; text?: string }> } | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { void ragApi.content(doc.id).then(setContent).catch((cause: Error) => setError(cause.message)); if (doc.state === 'review') void ragApi.quality(doc.id).then(setQuality).catch((cause: Error) => setError(cause.message)) }, [doc.id, doc.state])
  const pages = quality?.pages || content?.pages || []
  const visible = mode === 'pending' ? pages.filter((page) => !page.text || page.text.length === 0) : pages
  return <Modal open title={`原文与识别内容 · ${doc.name}`} width={1180} footer={null} onCancel={onClose} className="hy-review-modal">
    {error && <Alert type="error" showIcon message={error} />}
    <div className="hy-review-banner">内容来自 RAG 文档接口；缺少有效坐标时明确显示无法定位，不生成示例高亮。</div>
    <div className="hy-review-columns">
      <section className="hy-pdf-preview"><div className="hy-pdf-toolbar"><span>原文内容</span><span>{pages.length} 个单元</span></div><div className="hy-pdf-paper">{pages.map((page, index) => <div key={`${page.page}-${index}`} className="hy-ocr-block">{page.page ? `第 ${page.page} 页` : '页码未知'}：{page.text || '无法定位：接口未返回可显示原文'}</div>)}</div></section>
      <section className="hy-review-fields"><Tabs activeKey={mode} onChange={(key) => setMode(key as 'pending' | 'full')} items={[{ key: 'pending', label: `待核对内容 · ${visible.length}` }, { key: 'full', label: '全文核对' }]} /><div className="hy-review-list">{visible.map((item, index) => <div key={`${item.page}-${index}`} className="hy-review-item"><div className="hy-review-item-title"><strong>{item.page ? `第 ${item.page} 页` : '页码未知'}</strong></div><div className="hy-review-machine">机器识别：{item.text || '无文本'}</div><div className="hy-review-reason">原文坐标由 RAG 返回；当前接口未提供坐标时无法定位。</div></div>)}</div></section>
    </div><div className="hy-review-footer"><span>{doc.state === 'review' ? '待复核内容来自真实质量门禁' : '只读浏览原文'}</span><Space><Button onClick={onClose}>关闭</Button><Button type="primary" disabled>保存复核（需质量复核接口）</Button></Space></div>
  </Modal>
}

function RagToolbox({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [tab, setTab] = useState('processing')
  const [scope, setScope] = useState<RagScope>('law')
  const [reviewDoc, setReviewDoc] = useState<RagDoc | null>(null)
  const [docs, setDocs] = useState<RagDoc[]>([])
  const [listState, setListState] = useState<'loading' | 'loaded' | 'error'>('loading')
  const listRequest = useRef(0)
  const [error, setError] = useState('')
  const refreshDocs = async (clearError = true) => {
    const request = ++listRequest.current
    setListState('loading')
    if (clearError) setError('')
    try {
      const items = await ragApi.documents()
      if (request !== listRequest.current) return
      setDocs(items.map((item) => mapRagDoc(item as Record<string, unknown>)))
      setListState('loaded')
    } catch (cause) {
      if (request !== listRequest.current) return
      setError(cause instanceof Error ? cause.message : '文档列表读取失败')
      setListState('error')
    }
  }
  useEffect(() => {
    if (!open) return
    void refreshDocs()
    return () => { listRequest.current += 1 }
  }, [open])
  const hasProcessing = docs.some((doc) => doc.state === 'processing')
  useEffect(() => {
    if (!open || !hasProcessing) return
    const timer = window.setInterval(() => void refreshDocs(false), 5000)
    return () => window.clearInterval(timer)
  }, [open, hasProcessing])
  const addFiles = (files: File[]) => {
    setError('')
    void Promise.all(files.map((file) => ragApi.upload(file, scope).catch((cause: Error) => { setError(cause.message); return null }))).then(() => refreshDocs(false))
  }
  const tabDocs = docs.filter((doc) => doc.state === tab)
  const counts = { processing: docs.filter((doc) => doc.state === 'processing').length, ready: docs.filter((doc) => doc.state === 'ready').length, review: docs.filter((doc) => doc.state === 'review').length }
  return <><Drawer title="工具箱" placement="right" width={430} open={open} onClose={onClose} className="hy-tools-drawer">{error && <Alert type="error" showIcon message={error} />}<Tabs activeKey={tab} onChange={setTab} items={[{ key: 'processing', label: `处理中 ${listState === 'loaded' ? counts.processing : '…'}` }, { key: 'ready', label: `可检索 ${listState === 'loaded' ? counts.ready : '…'}` }, { key: 'review', label: `待复核 ${listState === 'loaded' ? counts.review : '…'}` }]} /><label className="hy-rag-scope">资料范围<select aria-label="资料范围" value={scope} onChange={(event) => setScope(event.target.value as RagScope)}>{ragScopeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label><Upload.Dragger multiple showUploadList={false} beforeUpload={(_file, files) => { addFiles(files); return false }} className="hy-rag-drop"><UploadOutlined /><div>点击选择文件，或拖入文件</div></Upload.Dragger>{listState === 'loading' && <p role="status">正在读取文档列表…</p>}{listState === 'loaded' && <p role="status">文档列表已读取 · 每 5 秒刷新处理中状态</p>}<List loading={listState === 'loading'} dataSource={listState === 'loaded' ? tabDocs : []} locale={{ emptyText: listState !== 'loaded' ? ' ' : tab === 'review' ? '暂无待复核资料' : '暂无资料' }} renderItem={(doc) => <List.Item className="hy-rag-item"><List.Item.Meta title={doc.name} description={doc.state === 'processing' ? <><Progress percent={Math.round((doc.stage / 5) * 100)} showInfo={false} status="active" /><span>{ragStages[Math.min(doc.stage, ragStages.length - 1)]} · {Math.min(doc.stage + 1, 6)}/6</span></> : doc.state === 'review' ? <span className="hy-review-reason">{doc.reason || 'OCR 结果需与原文核对'}</span> : '已可检索'} />{doc.state === 'review' && <Button type="link" onClick={() => setReviewDoc(doc)}>打开复核</Button>}{doc.state === 'ready' && <Button type="link" onClick={() => setReviewDoc(doc)}>浏览原文</Button>}</List.Item>} /></Drawer>{reviewDoc && <ReviewModal doc={reviewDoc} onClose={() => setReviewDoc(null)} />}</>
}

function AssistantReply({ message }: { message: AssistantMessage }) {
  const [expanded, setExpanded] = useState(Boolean(message.streaming))
  const [sourcesExpanded, setSourcesExpanded] = useState(false)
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
      <span className="hy-sr-only" role="status" aria-live="polite" aria-atomic="true">{citationAnnouncement}</span>
      {message.steps.length > 0 && <Collapse
        className="hy-execution" size="small" ghost
        activeKey={expanded ? ['execution'] : []}
        onChange={(keys) => setExpanded(keys.includes('execution'))}
        items={[{
          key: 'execution',
          label: <span>{message.streaming ? <LoadingOutlined spin /> : <CheckCircleOutlined />} {message.streaming ? '正在执行' : failed ? '执行已结束' : '执行完成'} · {message.steps.length} 项操作</span>,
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
            {citation.pdf_file && <Tooltip title={citation.page != null ? `打开 ${citation.doc_code || citation.label} 原件，第 ${citation.page} 页` : '引用未标定页码，将从原件第 1 页打开'}>
              <Button size="small" type="link" icon={<FileSearchOutlined />}
                aria-label={`打开${citation.doc_code || citation.label || '任务材料'}原件`}
                onClick={() => setPreviewCitation(citation)}>查看原件</Button>
            </Tooltip>}
          </Space>
        </li>)}</ol>,
      }]} />}
      {previewCitation && <PdfSourceViewer
        visible={Boolean(previewSource)} source={previewSource}
        title={`${previewCitation.doc_code || previewCitation.label || '任务材料'}原件`}
        onClose={() => setPreviewCitation(null)}
      />}
      {message.content && !message.streaming && <Typography.Paragraph className="hy-copy" copyable={{ text: message.content }}>复制答复</Typography.Paragraph>}
    </div>
  )
}

export default function AssistantView() {
  const [query, setQuery] = useSearchParams()
  const assistant = useAssistant(query.get('task_code') || query.get('task') || '')
  const { modal } = App.useApp()
  const [draft, setDraft] = useState('')
  const [uploadingAttachment, setUploadingAttachment] = useState(false)
  const [showJumpToLatest, setShowJumpToLatest] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [skillsOpen, setSkillsOpen] = useState(false)
  const [collaborationOpen, setCollaborationOpen] = useState(false)
  const [toolsOpen, setToolsOpen] = useState(false)
  const [messageMode, setMessageMode] = useState('问 AI')
  const [knowledgeScope, setKnowledgeScope] = useState<RagScope>('law')
  const [knowledgeResult, setKnowledgeResult] = useState<{ sources: Array<Record<string, unknown>>; warnings?: string[] } | null>(null)
  const role = useAuthStore((state) => state.role)
  const scrollArea = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const previousActiveId = useRef(assistant.activeId)
  const initialRouteSession = useRef(query.get('session_id'))
  const initialSessionPending = useRef(Boolean(query.get('session_id')))
  const hydratedRouteSession = useRef<string | null>(null)
  const pendingRouteSession = useRef<string | null>(null)
  const disabled = assistant.loading || assistant.switching || assistant.sending
  const activeSession = assistant.sessions.find((item) => item.id === assistant.activeId)
  const activeSkill = assistant.skills.find((skill) => skill.id === assistant.skillId)
  const requestedSession = query.get('session_id')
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
    if (assistant.loading) return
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
  }, [requestedSession, assistant.loading, assistant.activeId, assistant.selectSession, draft, modal])

  useEffect(() => {
    if (assistant.loading || assistant.switching) return
    if (pendingRouteSession.current !== null && pendingRouteSession.current === requestedSession) return
    if (initialSessionPending.current && requestedSession === initialRouteSession.current && assistant.activeId === null) return

    const nextQuery = new URLSearchParams(query)
    if (assistant.activeId === null) nextQuery.delete('session_id')
    else nextQuery.set('session_id', String(assistant.activeId))
    if (assistant.taskCode) nextQuery.set('task_code', assistant.taskCode)
    else nextQuery.delete('task_code')
    nextQuery.delete('task')
    if (nextQuery.toString() !== query.toString()) setQuery(nextQuery, { replace: true })
  }, [assistant.activeId, assistant.taskCode, assistant.loading, assistant.switching, query, requestedSession, setQuery])

  useEffect(() => {
    const area = scrollArea.current
    if (area && follow.current) area.scrollTop = area.scrollHeight
  }, [assistant.messages])

  useEffect(() => {
    if (previousActiveId.current !== null && assistant.activeId === null) {
      setDraft('')
      setMessageMode('问 AI')
    }
    previousActiveId.current = assistant.activeId
  }, [assistant.activeId])

  const submit = (value: string) => {
    if (value.trim().length > 8000) {
      assistant.setError('单条消息最多 8000 字，请精简后再发送。')
      return
    }
    follow.current = true
    setShowJumpToLatest(false)
    if (messageMode === '查知识库') {
      setKnowledgeResult(null)
      void ragApi.retrieval(value, knowledgeScope).then((result) => setKnowledgeResult(result)).catch((cause: Error) => assistant.setError(cause.message))
      setDraft('')
    } else if (messageMode === '发给成员' && assistant.shared) void assistant.discuss(value, () => setDraft(''))
    else void assistant.send(value, () => { setDraft(''); assistant.setSkillId(undefined) })
  }

  const history = <>
    <div className="hy-brand"><span className="hy-logo"><ThunderboltOutlined /></span><div><strong>慧眼助手</strong><small>审核协作空间</small></div></div>
    <Button block type="primary" icon={<PlusOutlined />} disabled={disabled} onClick={() => changeConversation(() => { assistant.newConversation(); setHistoryOpen(false) })}>新建会话</Button>
    <div className="hy-history-label">最近会话</div>
    {assistant.loading ? <Skeleton active paragraph={{ rows: 4 }} /> : assistant.sessions.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="开始你的第一轮问答" /> : <Conversations
      className="hy-conversations"
      items={assistant.sessions.map((item) => ({ key: String(item.id), label: `${item.shared ? '协作 · ' : ''}${item.title}`, disabled, icon: <HistoryOutlined /> }))}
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
      <Badge status={assistant.capabilities?.rag_available ? 'success' : 'default'} text={assistant.capabilitiesLoading ? '正在检查问答接入' : assistant.capabilities?.rag_available ? '问答知识库接入已启用' : '问答知识库接入待确认'} />
    </div>
  </>

  return <XProvider>
    <section className="hy-assistant" aria-label="慧眼助手">
      <aside className="hy-rail">{history}</aside>
      <Drawer title="会话记录" placement="left" open={historyOpen} onClose={() => setHistoryOpen(false)} width={290}><div className="hy-mobile-history">{history}</div></Drawer>
      <main className="hy-main">
        <header className="hy-toolbar">
          <div className="hy-title"><Button className="hy-mobile-button" type="text" aria-label="打开会话记录" icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)} /><strong>{activeSession?.title || '新会话'}</strong><Tag color={assistant.shared ? 'green' : 'blue'}>{assistant.shared ? '协作会话' : '审核辅助'}</Tag></div>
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
            <Tooltip title="更换任务会开启新的会话，避免混用材料"><SafetyCertificateOutlined className="hy-muted" /></Tooltip>
            <Button aria-label="业务技能" icon={<ThunderboltOutlined />} onClick={() => setSkillsOpen(true)}>业务技能</Button>
            <Button aria-label="工具箱" icon={<FileSearchOutlined />} onClick={() => setToolsOpen(true)}>工具箱</Button>
            {role === 'reviewer' && <Tooltip title={assistant.activeId ? '专家库、成员和共享权限' : '先开始一段对话，再邀请同事'}><Button disabled={!assistant.activeId} onClick={() => setCollaborationOpen(true)}>专家与成员</Button></Tooltip>}
          </Space>
        </header>

        <div className="hy-chat-scroll" ref={scrollArea} onScroll={() => {
          const area = scrollArea.current
          if (area) {
            follow.current = area.scrollHeight - area.scrollTop - area.clientHeight < 100
            setShowJumpToLatest(!follow.current && assistant.messages.length > 0)
          }
        }}>
          <div className="hy-chat-content">
            {assistant.switching ? <Skeleton active paragraph={{ rows: 8 }} /> : assistant.messages.length === 0 ? <div className="hy-welcome">
              <span className="hy-welcome-logo"><ThunderboltOutlined /></span>
              <span className="hy-eyebrow">EVIDENCE → INSIGHT → ACTION</span>
              <h1>让每一次审核，<br />都有据可循。</h1>
              <p>一起读材料、找依据、理清风险。<br />把判断所需的信息留给你，把重复工作交给助手。</p>
              {assistant.taskCode && <Tag color="blue">当前任务：{assistant.taskCode}</Tag>}
              <div className="hy-suggestions">{suggestions.map((item) => <button key={item.title} disabled={disabled} onClick={() => { setDraft(item.prompt) }}>
                {item.icon}<strong>{item.title}</strong><span>{item.caption}</span>
              </button>)}</div>
            </div> : <div className="hy-messages" role="log" aria-label="聊天记录" aria-live="off">
              {assistant.messages.map((message) => <Bubble key={message.id}
                className={message.role === 'user' ? 'hy-user-message' : 'hy-assistant-message'}
                placement={message.role === 'user' ? 'end' : 'start'}
                variant={message.role === 'user' ? 'filled' : 'borderless'}
                avatar={{ icon: message.role === 'user' ? <UserOutlined /> : <ThunderboltOutlined />, style: { background: message.role === 'user' ? '#edf1f8' : '#315fc4', color: message.role === 'user' ? '#58657d' : '#fff' } }}
                header={message.role === 'user' ? message.author_name || (assistant.shared ? '审核成员' : '你') : '慧眼助手'}
                content={message.role === 'user' ? <div className="hy-user-text">{message.content}</div> : <AssistantReply message={message} />}
              />)}
            </div>}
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
          {assistant.shared && <div className="hy-collab-mode"><Segmented aria-label="消息发送方式" options={['问 AI', '发给成员']} value={messageMode} onChange={setMessageMode} disabled={assistant.sending} /><span className="hy-muted">{messageMode === '问 AI' ? '本轮回答将对全部会话成员可见' : '仅发给会话成员，不调用模型'}</span></div>}
          {assistant.activeRun && !assistant.sending && <Alert type="info" showIcon message="会话中的 AI 正在工作，执行状态会自动同步。" action={activeSession?.can_manage ? <Button size="small" onClick={() => { void collaborationApi.cancel(assistant.activeId!, assistant.activeRun!.id).then(assistant.refreshSession).catch((cause: Error) => assistant.setError(cause.message)) }}>停止运行</Button> : undefined} />}
          {assistant.error && <Alert type="error" showIcon message={assistant.error} closable onClose={() => assistant.setError('')} />}
          {knowledgeResult && <Alert type="info" showIcon message={`知识库返回 ${knowledgeResult.sources.length} 条原文依据`} description={<div>{knowledgeResult.sources.slice(0, 5).map((item, index) => <div key={`${String(item.document_id)}-${index}`}><strong>{String(item.document_name || item.document_id || '来源')}</strong>：{String(item.content || '')}</div>)}{knowledgeResult.warnings?.map((warning) => <div key={warning}>提示：{warning}</div>)}</div>} />}
          {assistant.notice && <Alert type="warning" showIcon message={assistant.notice} />}
          {!assistant.capabilitiesLoading && assistant.capabilities?.configured && !assistant.capabilities.rag_available &&
            <Alert type="info" showIcon message="问答知识库接入待确认；文档读取状态请查看工具箱。" />}
          {!assistant.loading && !assistant.capabilities?.configured && <Alert type="warning" showIcon
            message={assistant.capabilities?.message || '暂未确认模型服务状态，请检查后端与 OpenCode runtime。'}
            action={<Button size="small" icon={<ReloadOutlined />} onClick={() => void assistant.refreshCapabilities()}>重新检查</Button>} />}
          <ConversationFiles sessionId={assistant.activeId} ensureSession={assistant.prepareWorkspace} disabled={disabled||Boolean(assistant.activeRun)} onUploading={setUploadingAttachment} revision={`${assistant.messages.length}:${assistant.sending}:${assistant.activeRun?.id||''}`}/>
          <Sender value={draft} onChange={setDraft} onSubmit={uploadingAttachment?undefined:submit} onCancel={assistant.stop}
            loading={assistant.sending} disabled={assistant.loading || assistant.switching || uploadingAttachment}
            placeholder={assistant.taskCode ? '询问此任务的风险、依据或复核建议…' : '输入问题，或关联任务后开始审核问答…'}
            autoSize={{ minRows: 2, maxRows: 6 }}
            actions={(_, { components: { SendButton, LoadingButton } }) => assistant.sending
              ? <LoadingButton aria-label="停止接收" title="停止接收" />
              : <SendButton aria-label="发送消息" title={waitingForRun ? '请等待当前运行完成，或先停止运行' : '发送消息'} disabled={!draft.trim() || assistant.loading || assistant.switching || waitingForRun || uploadingAttachment} />}
            header={<div className="hy-sender-options"><Segmented size="small" options={['问 AI', '查知识库']} value={messageMode === '发给成员' ? '问 AI' : messageMode} onChange={(value) => setMessageMode(String(value))} />{messageMode === '查知识库' && <Select aria-label="查询资料范围" size="small" value={knowledgeScope} options={ragScopeOptions} onChange={setKnowledgeScope} disabled={assistant.sending} />}{activeSkill && <span className="hy-selected-skill"><ThunderboltOutlined /> 本轮技能：<Tag closable onClose={() => assistant.setSkillId(undefined)}>{activeSkill.name}</Tag></span>}</div>}
          />
          <div className="hy-composer-footer"><span role="status">{assistant.sending ? '正在处理；离开页面后可在会话记录中恢复，点击停止会取消运行' : waitingForRun ? '正在恢复本轮执行，请等待完成或先停止运行' : 'Enter 发送 · Shift + Enter 换行'}</span><span>审核结论须由有权限人员确认</span></div>
        </div>
      </main>
      <CollaborationPanel open={collaborationOpen} onClose={() => setCollaborationOpen(false)} session={activeSession} onChanged={assistant.refreshSession} context={assistant.messages.slice(-8).map((message) => message.content).join('\n')} />
      <RagToolbox open={toolsOpen} onClose={() => setToolsOpen(false)} />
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
