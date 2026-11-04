import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert, Button, Dropdown, Input, Segmented, Select, Spin, Tooltip, Typography } from 'antd'
import { CloseOutlined, ExpandOutlined, MinusOutlined, PaperClipOutlined, PlusOutlined, SendOutlined, ShrinkOutlined, StopOutlined, TeamOutlined } from '@ant-design/icons'
import { useAssistant } from '@/assistant/useAssistant'
import { renderMarkdownWithEvidence } from '@/assistant/markdown'
import { ConversationFiles } from '@/assistant/ConversationFiles'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { MemberPresence } from '@/assistant/MemberPresence'
import { KnowledgeSource } from '@/assistant/KnowledgeLibrary'
import { isRagLocator, type RagSource } from '@/assistant/ragApi'
import type { AssistantCitation } from '@/assistant/types'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import '@/assistant/assistant-panels.css'
import './WorkbenchAssistant.css'

export interface WorkbenchAssistantContext {
  key: string
  label: string
  text: string
  docId?: string
  page?: number
}

export interface WorkbenchAssistantProps {
  taskCode: string
  context?: WorkbenchAssistantContext
  onCollapse?: () => void
  onExpand?: () => void
  expanded?: boolean
}

function externalUrl(value?: string) {
  try {
    const url = new URL(value || '')
    return ['https:', 'http:'].includes(url.protocol) ? url.href : undefined
  } catch { return undefined }
}

// Task changes remount the adapter so pending drafts/references cannot leak to another case.
export default function WorkbenchAssistant(props: WorkbenchAssistantProps) {
  return <WorkbenchAssistantRoom key={props.taskCode} {...props} />
}

function WorkbenchAssistantRoom({ taskCode, context, onCollapse, onExpand, expanded }: WorkbenchAssistantProps) {
  const assistant = useAssistant(taskCode)
  const [draft, setDraft] = useState('')
  const [references, setReferences] = useState<WorkbenchAssistantContext[]>([])
  const [selectedText, setSelectedText] = useState('')
  const [filesOpen, setFilesOpen] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [collaborationOpen, setCollaborationOpen] = useState(false)
  const [mode, setMode] = useState('问 AI')
  const [ragSource, setRagSource] = useState<RagSource | null>(null)
  const [pdfSource, setPdfSource] = useState<AssistantCitation | null>(null)
  const panel = useRef<HTMLElement>(null)
  const messages = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const busy = assistant.loading || assistant.switching || assistant.sending || uploading
  const waiting = Boolean(assistant.activeRun) && mode !== '发给成员'
  const sessions = assistant.sessions.filter(session => session.task_code === taskCode)
  const activeSession = sessions.find(session => session.id === assistant.activeId)
  const pageLabel = (page?: number) => Number.isInteger(page) && Number(page) > 0 ? `第 ${page} 页` : '位置未标定'

  useEffect(() => {
    const capture = () => {
      const selection = window.getSelection()
      if (!selection || selection.isCollapsed || !selection.rangeCount) return
      const range = selection.getRangeAt(0)
      const node = range.commonAncestorContainer
      const element = node instanceof Element ? node : node.parentElement
      if (panel.current?.contains(node) || element?.closest('input, textarea, [contenteditable="true"]')) return
      setSelectedText(selection.toString().trim())
    }
    document.addEventListener('selectionchange', capture)
    return () => document.removeEventListener('selectionchange', capture)
  }, [])

  useEffect(() => {
    if (follow.current && messages.current) messages.current.scrollTop = messages.current.scrollHeight
  }, [assistant.messages])

  const addReference = (reference: WorkbenchAssistantContext) => {
    setReferences(items => items.some(item => item.key === reference.key)
      ? items.map(item => item.key === reference.key ? { ...reference } : item)
      : [...items, { ...reference }])
  }

  const send = (organize = false) => {
    if (!draft.trim() || busy || (organize ? assistant.activeRun : waiting) || !taskCode || assistant.taskCode !== taskCode) return
    const question = organize ? `请根据下面的问题和用户选定的引用，整理一份可供专家讨论的简短咨询稿。\n读取当前任务中与问题相关的获授权材料和已有审核结果，说明问题、必要背景、比较点、需要专家判断的事项，附可核对的文件编号和真实页码；未标定的页码不要猜测。用户补充的背景与原件已证明的事实分开表述，疑点如实保留，不为整理而重新审核全案。仅返回可编辑的咨询正文，不邀请、不发送给任何人，不修改字段、材料关系、正式邮件或流程。\n\n用户的问题与补充：\n${draft.trim()}` : draft.trim()
    const content = references.length ? `${question}\n\n以下为用户选择的参考内容，请区分用户补充与原件事实，仅解释，不修改业务数据或流程：\n${references.map((item, index) =>
      `\n[用户引用 ${index + 1}] ${item.label}${item.docId ? ` · 文件ID：${item.docId}` : ''} · ${pageLabel(item.page)}\n${item.text || '仅提供文件标识，原文请从当前任务获授权材料读取。'}`,
    ).join('\n')}` : question
    if (content.length > 8000) {
      assistant.setError('问题与引用合计超过 8000 字，请缩短问题或移除部分引用后发送。')
      return
    }
    follow.current = true
    if (organize) setMode('问 AI')
    const accepted = () => { setDraft(''); setReferences([]) }
    if (!organize && mode === '发给成员' && assistant.shared) void assistant.discuss(content, accepted)
    else void assistant.send(content, accepted, { source_policy: 'auto' })
  }

  const openCollaboration = async () => {
    if (busy || assistant.activeRun || assistant.taskCode !== taskCode) return
    if (await assistant.prepareCollaboration()) setCollaborationOpen(true)
  }

  const showCitation = (citation: AssistantCitation) => {
    if (isRagLocator(citation.reader_url) || isRagLocator(citation.source_url)) {
      setRagSource({ document_id: citation.document_id, document_name: citation.label, chunk_id: citation.chunk_id,
        reader_url: isRagLocator(citation.reader_url) ? citation.reader_url : undefined,
        source_url: isRagLocator(citation.source_url) ? citation.source_url : undefined, page: citation.page })
    } else if (citation.pdf_file) setPdfSource(citation)
  }

  return <section className="wb-assistant" ref={panel} aria-label="慧眼助手">
    <header className="wb-assistant-header">
      <div><strong>慧眼助手</strong><span>只读解释 · {taskCode || '未关联任务'}</span></div>
      <div className="wb-assistant-actions">
        {onExpand && <Tooltip title={expanded ? '恢复侧栏' : '展开助手'}><Button type="text" size="small" aria-label={expanded ? '恢复慧眼侧栏' : '展开慧眼助手'} icon={expanded ? <ShrinkOutlined /> : <ExpandOutlined />} onClick={onExpand} /></Tooltip>}
        {onCollapse && <Tooltip title="收起助手"><Button type="text" size="small" aria-label="收起慧眼助手" icon={<MinusOutlined />} onClick={onCollapse} /></Tooltip>}
      </div>
    </header>
    <div className="wb-assistant-sessions">
      <Select aria-label="当前任务的慧眼会话" placeholder="新会话" value={assistant.activeId ?? undefined} disabled={busy || Boolean(assistant.activeRun)}
        options={sessions.map(item => ({ value: item.id, label: `${item.shared ? '协作 · ' : ''}${item.title}` }))}
        onChange={id => { void assistant.selectSession(id).then(ok => { if (ok) { setDraft(''); setReferences([]); setMode('问 AI'); follow.current = true } }) }} />
      <Tooltip title="新建本任务会话"><Button size="small" icon={<PlusOutlined />} aria-label="新建本任务会话" disabled={busy || Boolean(assistant.activeRun)} onClick={() => {
        assistant.newConversation(taskCode); setDraft(''); setReferences([]); setMode('问 AI')
      }} /></Tooltip>
      <Link to={`/assistant?task_code=${encodeURIComponent(taskCode)}${assistant.activeId ? `&session_id=${assistant.activeId}` : ''}`}>完整页</Link>
    </div>
    <div className="wb-assistant-messages" ref={messages} role="log" aria-label="慧眼对话" aria-busy={assistant.sending}
      onScroll={() => { const el = messages.current; if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 70 }}>
      {assistant.loading ? <Spin tip="正在读取会话" /> : !assistant.messages.length && <div className="wb-assistant-empty">
        <strong>从你的问题开始</strong><p>询问材料、审核结果或条款依据，也可以先写背景，再引用当前内容。</p>
        <small>聊天不修改字段、关联、正式邮件或审核流程。</small>
      </div>}
      {assistant.messages.map(message => <article key={message.id} className={`wb-assistant-message wb-assistant-message-${message.role}`}>
        <div className="wb-assistant-author">{message.author_name || (message.role === 'assistant' ? '慧眼' : '我')}{message.streaming && <Spin size="small" />}</div>
        {message.role === 'user' ? <div className="wb-assistant-user-text">{message.content}</div> : <>
          <div className="wb-assistant-markdown" dangerouslySetInnerHTML={{ __html: renderMarkdownWithEvidence(message.content, message.citations, message.id) }} onClick={event => {
            const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('[data-citation-reference]')
            if (!link) return
            event.preventDefault()
            const target = event.currentTarget.parentElement?.querySelector<HTMLElement>(`[data-evidence="${link.dataset.citationReference}"]`)
            if (target) { const details = target.closest('details'); if (details) details.open = true; target.scrollIntoView({ block: 'nearest' }); target.focus() }
          }} />
          {!message.content && <span className="wb-assistant-muted">{message.streaming ? '正在准备答复…' : '本轮未获得答复内容'}</span>}
          {!!message.steps.length && <details className="wb-assistant-details"><summary>执行记录 · {message.steps.length} 项</summary>{message.steps.map(step => <p key={step.key}>{step.label} · {step.status === 'running' ? '进行中' : step.status === 'error' ? '失败' : '完成'}{step.detail && `：${step.detail}`}</p>)}</details>}
          {!!message.citations.length && <details className="wb-assistant-details"><summary>参考依据 · {message.citations.length} 条</summary>{message.citations.map((citation, index) => <div className="wb-assistant-source" tabIndex={-1} data-evidence={citation.reference_id} key={`${citation.id}:${index}`}>
            <strong>{citation.reference_id ? `[${citation.reference_id}] ` : ''}{citation.label || citation.source}</strong><small>{pageLabel(citation.page ?? undefined)}</small>
            {citation.detail && <p>{citation.detail}</p>}
            {(isRagLocator(citation.reader_url) || isRagLocator(citation.source_url) || citation.pdf_file) && <Button type="link" size="small" onClick={() => showCitation(citation)}>查看来源</Button>}
            {(externalUrl(citation.source_url) || externalUrl(citation.reader_url)) && <a href={externalUrl(citation.source_url) || externalUrl(citation.reader_url)} target="_blank" rel="noopener noreferrer">打开来源网页</a>}
          </div>)}</details>}
          {message.status === 'completed' && !message.citations.length && <small className="wb-assistant-muted">本轮未提供可核验引用，请结合原件核对。</small>}
          {['error', 'stopped'].includes(message.status) && <p className="wb-assistant-incomplete">{message.status === 'stopped' ? '已停止接收，答复可能不完整。' : '本轮未完成，请查看错误提示。'}</p>}
          {message.content && !message.streaming && <div className="wb-assistant-reply-actions">
            <Typography.Paragraph copyable={{ text: message.content }} className="wb-assistant-copy">复制答复</Typography.Paragraph>
            {message.status === 'completed' && <Button type="link" size="small" disabled={busy || Boolean(assistant.activeRun)} onClick={() => setDraft(value => [value.trim(), message.content].filter(Boolean).join('\n\n'))}>带入输入框</Button>}
          </div>}
        </>}
      </article>)}
    </div>
    <div className="wb-assistant-composer">
      {assistant.error && <Alert type="error" showIcon message={assistant.error} closable onClose={() => assistant.setError('')} />}
      {assistant.notice && <Alert type="warning" showIcon message={assistant.notice} />}
      {assistant.capabilities?.configured === false && <Alert type="warning" message={assistant.capabilities.message || '问答服务尚未就绪'} action={<Button size="small" loading={assistant.capabilitiesLoading} onClick={() => void assistant.refreshCapabilities()}>重新检查</Button>} />}
      {references.length > 0 && <div className="wb-assistant-references" aria-label="待发送引用">{references.map(item => <div className="wb-assistant-reference" key={item.key}>
        <div><strong>{item.label}</strong><small>{pageLabel(item.page)}</small><p>{item.text || '按文件标识读取获授权原文'}</p></div>
        <Button type="text" size="small" icon={<CloseOutlined />} aria-label={`移除引用：${item.label}`} onClick={() => setReferences(items => items.filter(reference => reference.key !== item.key))} />
      </div>)}</div>}
      <Input.TextArea aria-label="向慧眼提问" placeholder="输入问题或补充背景…" value={draft} autoSize={{ minRows: 3, maxRows: 7 }} disabled={assistant.switching}
        onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send() } }} />
      <div className="wb-assistant-composer-actions">
        <Dropdown trigger={['click']} menu={{ items: [
          { key: 'context', label: context ? `引用：${context.label}` : '引用当前材料或比对项', disabled: !context || (!context.text && !context.docId) },
          { key: 'selection', label: '引用选中文字', disabled: !selectedText },
          { type: 'divider' }, { key: 'files', label: filesOpen ? '收起会话附件' : '会话附件' },
        ], onClick: ({ key }) => {
          if (key === 'context' && context) addReference(context)
          if (key === 'selection' && selectedText) addReference({ key: `selection:${selectedText}`, label: '用户选中文字（来源位置未标定）', text: selectedText })
          if (key === 'files') setFilesOpen(value => !value)
        } }}><Button icon={<PaperClipOutlined />} size="small" disabled={busy}>引用 / 附件</Button></Dropdown>
        <Button size="small" disabled={!draft.trim() || busy || Boolean(assistant.activeRun) || assistant.taskCode !== taskCode} onClick={() => send(true)}>AI 整理咨询</Button>
        <Tooltip title="沿用当前会话邀请同事讨论，不改变审核流程"><Button icon={<TeamOutlined />} size="small" disabled={busy || Boolean(assistant.activeRun) || assistant.taskCode !== taskCode} onClick={() => void openCollaboration()}>协作</Button></Tooltip>
        <div className="wb-assistant-send-actions">
          {assistant.shared && <Segmented size="small" aria-label="发送方式" options={['问 AI', '发给成员']} value={mode} disabled={busy} onChange={value => setMode(String(value))} />}
          {(assistant.sending || assistant.activeRun) && mode !== '发给成员' ? <Button size="small" icon={<StopOutlined />} disabled={!assistant.sending} onClick={assistant.stop}>停止</Button> : <Button type="primary" size="small" icon={<SendOutlined />} loading={assistant.sending} disabled={!draft.trim() || busy || waiting || !taskCode || assistant.taskCode !== taskCode} onClick={() => send()}>{mode === '发给成员' ? '发给成员' : '发送'}</Button>}
        </div>
      </div>
      {filesOpen && <ConversationFiles sessionId={assistant.activeId} ensureSession={assistant.prepareWorkspace} disabled={busy || Boolean(assistant.activeRun)} onUploading={setUploading} revision={`${assistant.messages.length}:${assistant.sending}:${assistant.activeRun?.id || ''}`} />}
      {activeSession && <MemberPresence session={activeSession} revision={assistant.membershipEvents.length} onChanged={assistant.refreshSession} />}
      <small className="wb-assistant-muted">Enter 发送，Shift + Enter 换行。咨询稿可带入输入框修改后再发给成员；加入引用不会自动发送。图片附件暂不支持。</small>
    </div>
    <CollaborationPanel open={collaborationOpen} onClose={() => setCollaborationOpen(false)} session={activeSession} onChanged={assistant.refreshSession} context={[draft, ...references.map(item => item.text)].join('\n')} showShowcase={false} />
    {ragSource && <KnowledgeSource source={ragSource} onClose={() => setRagSource(null)} />}
    {pdfSource?.pdf_file && <PdfSourceViewer visible source={{ pdf_file: pdfSource.pdf_file, doc_code: pdfSource.doc_code || pdfSource.label, page: Number.isInteger(pdfSource.page) && Number(pdfSource.page) > 0 ? Number(pdfSource.page) : 1, bbox: [] }} title={`${pdfSource.label || '材料'}原件${pdfSource.page == null ? '（未标定页码，从第 1 页打开）' : ''}`} onClose={() => setPdfSource(null)} />}
  </section>
}
