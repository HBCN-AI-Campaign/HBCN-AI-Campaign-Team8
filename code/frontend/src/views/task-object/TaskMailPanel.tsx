import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Alert, Button, Card, Empty, Input, Select, Space, Spin, Typography } from 'antd'
import type { BusinessReviewRun } from '@/types'
import { reviewVersionKey } from './reviewSnapshot'
import { mailEml, mailText } from './feedbackMail'
import { taskMailApi } from './taskMailApi'
import { useTaskMail } from './useTaskMail'
import OutlookSendDemo, { type OutlookDemoAttachment } from './OutlookSendDemo'
import { taskMailExpected, type TaskMailContent, type TaskMailExpected, type TaskMailSnapshot, type TaskMailVersion } from './taskMailTypes'
import './TaskMailPanel.css'

interface Props {
  code: string
  review?: BusinessReviewRun | null
  onReviewRecorded?: () => void
  headless?: boolean
  refreshSlotId?: string
  senderEmail?: string
  attachments?: OutlookDemoAttachment[]
}
const empty: TaskMailContent = { recipient: '', subject: '', body: '', language: 'zh' }
const contentOf = (value: TaskMailContent | null): TaskMailContent => value
  ? { recipient: value.recipient, subject: value.subject, body: value.body, language: value.language } : empty

export default function TaskMailPanel({ code, review, onReviewRecorded, headless = false, refreshSlotId, senderEmail, attachments }: Props) {
  const { snapshot, loading, busy, error, refresh, command } = useTaskMail(code, review ? reviewVersionKey(review) : '')
  const [draft, setDraft] = useState<TaskMailContent>(empty)
  const [dirty, setDirty] = useState(false)
  const [writing, setWriting] = useState(false)
  const [base, setBase] = useState<TaskMailExpected | null>(null)
  const [history, setHistory] = useState<TaskMailVersion | null>(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState('')
  const historyRequest = useRef(0)
  useEffect(() => {
    setDirty(false); setWriting(false); setDraft(empty); setBase(null); setHistory(null); setHistoryError(''); historyRequest.current += 1
    return () => { historyRequest.current += 1 }
  }, [code])
  useEffect(() => {
    if (snapshot && !dirty) { setDraft(contentOf(snapshot.current)); setBase(taskMailExpected(snapshot)) }
    else if (snapshot) setBase(current => current && current.expected_version_id === (snapshot.current?.id ?? null)
      ? taskMailExpected(snapshot) : current)
  }, [snapshot, dirty])
  const accept = (next: TaskMailSnapshot | null) => {
    if (next) { setDirty(false); setDraft(contentOf(next.current)); setBase(taskMailExpected(next)); setHistory(null) }
  }
  const edit = (key: keyof TaskMailContent, value: string) => {
    setDraft(current => ({ ...current, [key]: value })); setDirty(true)
  }
  const selectHistory = async (id: number | undefined) => {
    const request = ++historyRequest.current
    if (id == null) { setHistory(null); setHistoryLoading(false); return }
    setHistoryLoading(true); setHistoryError('')
    try {
      const version = await taskMailApi.version(code, id)
      if (request === historyRequest.current) setHistory(version)
    } catch {
      if (request === historyRequest.current) setHistoryError('旧版本读取失败，请重新选择。')
    } finally { if (request === historyRequest.current) setHistoryLoading(false) }
  }
  const displayed = history ?? draft
  const displayedVersion = history ?? snapshot?.current
  const readOnly = !snapshot?.can_edit || Boolean(history) || busy || historyLoading
  const localConflict = Boolean(dirty && snapshot && base?.expected_version_id !== (snapshot.current?.id ?? null))
  const showEditor = Boolean(snapshot?.current || history || writing)
  const [refreshSlotEl, setRefreshSlotEl] = useState<HTMLElement | null>(null)
  useEffect(() => {
    if (!refreshSlotId) { setRefreshSlotEl(null); return }
    let tries = 0
    const find = () => {
      const node = document.getElementById(refreshSlotId)
      if (node) { setRefreshSlotEl(node); return }
      if (tries++ < 20) window.setTimeout(find, 50)
    }
    find()
  }, [refreshSlotId, code])
  const download = () => {
    const version = history ?? snapshot?.current
    if (!version) return
    const blob = new Blob([mailEml({ to: displayed.recipient, subject: displayed.subject, body: displayed.body,
      reviewVersion: { schema: 'business-review-version/1', status: version.review_run_id ? 'recorded' : 'not_run',
        task_code: code, run_id: version.review_run_id, input_hash: version.input_hash,
        rule_snapshot_status: 'not_recorded', rule_snapshot_hash: null, binding_hash: null } })], { type: 'message/rfc822' })
    const url = URL.createObjectURL(blob), link = document.createElement('a')
    link.href = url; link.download = `${code}-mail-v${version.id}.eml`; link.click(); URL.revokeObjectURL(url)
  }
  const refreshButton = <Button size="small" disabled={busy} loading={loading} onClick={() => void refresh()}>刷新</Button>
  const inner = (
    <Spin spinning={loading || historyLoading}>
      {error && <Alert type="error" showIcon message={error} />}
      {snapshot && <>
        {snapshot.current && <div className="task-mail-version"><span>{snapshot.sync_status === 'synced' ? '已同步本轮审核结果' : '尚未同步本轮审核结果'}</span>
          <span>{snapshot.reviewed
            ? `当前邮件已复核${snapshot.review_record ? `（复核人ID ${snapshot.review_record.actor_id} · ${snapshot.review_record.created_at}）` : ''}`
            : '当前邮件尚未复核'}</span></div>}
        {snapshot.current && snapshot.sync_status !== 'synced' && <Alert type="warning" showIcon banner className="review-compact-alert" message={<span>邮件尚未同步本轮结果<span className="review-compact-alert-hint">原稿已保留。{snapshot.can_edit ? '请在下方同步本轮变化。' : '请由经办人同步本轮变化。'}{snapshot.sync_error && <details><summary>查看原因</summary>{snapshot.sync_error}</details>}</span></span>} />}
        {dirty && <Alert type="info" showIcon message={localConflict ? '服务器已有新稿；本地编辑已保留，旧版本保存会被拒绝，请先核对。' : '有未保存的编辑；保存后才成为共享正式版本。'} />}
        {(snapshot.versions.length > 0 || snapshot.review_record) && <details className="task-mail-audit"><summary>版本与复核记录</summary>
        <Space wrap className="task-mail-history"><span>版本回看</span><Select aria-label="查看邮件旧版本" allowClear placeholder="当前稿" style={{ minWidth: 240 }}
          value={history?.id} onChange={id => void selectHistory(id)}
          options={snapshot.versions.map(version => ({ value: version.id, label: `v${version.id} · ${version.origin === 'maker' ? '经办人编辑' : '流程AI同步'} · ${version.created_at}` }))} />
        </Space>
        {displayedVersion && <p>{history ? '所选历史邮件' : '当前邮件'} v{displayedVersion.id} · 审核 #{displayedVersion.review_run_id ?? '未绑定'}</p>}
        {displayedVersion?.changes_summary && <p className="task-mail-changes">{displayedVersion.changes_summary}</p>}
        {snapshot.review_record && !history && <Typography.Paragraph type="secondary">复核记录：邮件 v{snapshot.review_record.version_id} · 审核 #{snapshot.review_record.review_run_id} · 复核人ID {snapshot.review_record.actor_id} · {snapshot.review_record.created_at}</Typography.Paragraph>}
        </details>}
        {historyError && <Alert type="error" message={historyError} />}
        {history && <Alert type="info" showIcon banner className="review-compact-alert"
          message={<span>正在查看历史 v{history.id} · 审核 #{history.review_run_id ?? '未绑定'}（只读）
            <span className="review-compact-alert-hint">{history.reviews?.length ? history.reviews.map(record => `复核人ID ${record.actor_id} · ${record.created_at}`).join('；') : '此历史版本无复核记录。'}</span></span>} />}
        {!showEditor && <Empty className="task-mail-empty" image={Empty.PRESENTED_IMAGE_SIMPLE} description={snapshot.current_review.is_current ? '尚未生成回复邮件' : '请先完成本轮审核，再生成回复邮件'}>
          {snapshot.can_edit ? <Space wrap>
            <Button type="primary" loading={busy} disabled={!snapshot.current_review.is_current}
              onClick={async () => accept(await command(() => taskMailApi.sync(code, taskMailExpected(snapshot))))}>按当前审核生成邮件</Button>
            <Button disabled={busy} onClick={() => setWriting(true)}>自行编写</Button>
          </Space> : <span className="task-mail-note">等待经办人生成或保存邮件。</span>}
          {snapshot.sync_status === 'failed' && <Alert type="warning" showIcon banner className="review-compact-alert" message={<span>邮件生成未完成，可重试{snapshot.sync_error && <span className="review-compact-alert-hint"><details><summary>查看原因</summary>{snapshot.sync_error}</details></span>}</span>} />}
        </Empty>}
        {showEditor && <><details className="task-mail-audit task-mail-fields"><summary>收件人与主题</summary>
        <div className="task-mail-row">
          <label className="task-mail-label task-mail-field"><span className="task-mail-field-label">收件人</span><Input aria-label="正式邮件收件人" readOnly={readOnly} value={displayed.recipient} onChange={event => edit('recipient', event.target.value)} /></label>
          <label className="task-mail-label task-mail-field"><span className="task-mail-field-label">主题</span><Input aria-label="正式邮件主题" readOnly={readOnly} value={displayed.subject} onChange={event => edit('subject', event.target.value)} /></label>
        </div>
        </details>
        <label className="task-mail-label task-mail-body"><span className="task-mail-field-label">正文</span><Input.TextArea aria-label="正式邮件正文" readOnly={readOnly} value={displayed.body}
          autoSize={{ minRows: 12, maxRows: 26 }} onChange={event => edit('body', event.target.value)} placeholder="填写回复邮件正文…" /></label>
        <Space wrap className="task-mail-actions">
          {snapshot.can_edit && !history && <>
            <OutlookSendDemo key={code} content={displayed} senderEmail={senderEmail} attachments={attachments} disabled={busy || historyLoading} />
            <Button type={dirty ? 'primary' : 'default'} loading={busy} disabled={!dirty || !base || !draft.subject.trim() || !draft.body.trim()}
              onClick={async () => { if (base) accept(await command(() => taskMailApi.save(code, { ...base, ...draft }))) }}>保存正式稿</Button>
            <Button type={!dirty && snapshot.sync_status !== 'synced' ? 'primary' : 'default'} loading={busy} disabled={dirty || !snapshot.current_review.is_current}
              onClick={async () => accept(await command(() => taskMailApi.sync(code, taskMailExpected(snapshot))))}>
              {snapshot.current ? '同步本轮变化／重试' : '按当前审核生成邮件'}</Button>
          </>}
          {snapshot.can_review && !history && <Button type="primary" loading={busy}
            disabled={!snapshot.current || snapshot.sync_status !== 'synced' || snapshot.reviewed}
            onClick={async () => {
              if (!snapshot.current || snapshot.current_review.run_id == null || !snapshot.current_review.findings_hash) return
              const next = await command(() => taskMailApi.review(code, { expected_version_id: snapshot.current!.id,
                expected_review_run_id: snapshot.current_review.run_id!, findings_hash: snapshot.current_review.findings_hash! }))
              if (next?.reviewed) onReviewRecorded?.()
            }}>确认已复核当前邮件</Button>}
          <Button disabled={dirty || !(history || snapshot.current)} onClick={download}>下载邮件草稿 .eml</Button>
          <Button disabled={dirty || !(history || snapshot.current)} onClick={() => {
            void navigator.clipboard.writeText(mailText({ to: displayed.recipient, subject: displayed.subject, body: displayed.body })).catch(() => setHistoryError('复制失败，请选择正文手动复制。'))
          }}>复制邮件</Button>
        </Space>
        </>}
        <p className="task-mail-note">{!snapshot.can_review && !snapshot.can_edit ? '已归档邮件只读。' : ''} 邮件需另行发送。</p>
      </>}
    </Spin>
  )
  return <>
    {headless
      ? <div className="task-mail-panel task-mail-headless">{inner}</div>
      : <Card size="small" className="task-mail-panel" title="正式回复邮件" extra={refreshButton}>{inner}</Card>}
    {headless && refreshSlotId && refreshSlotEl && createPortal(refreshButton, refreshSlotEl)}
  </>
}
