import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Modal, Select } from 'antd'
import { SendOutlined } from '@ant-design/icons'
import { api, apiErrorMessage } from '@/api'
import type { Reviewer, TaskOut } from '@/types'

export default function SubmitReviewAction({ code, disabled, onSubmitted }: {
  code: string; disabled: boolean; onSubmitted: (task: TaskOut) => void
}) {
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const [reviewers, setReviewers] = useState<Reviewer[]>([])
  const [reviewerId, setReviewerId] = useState<number>()
  const [loading, setLoading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const alive = useRef(true)
  const busy = useRef(false)
  const reviewerRead = useRef(0)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  async function loadReviewers() {
    const request = ++reviewerRead.current
    setLoading(true); setError('')
    try {
      const rows = await api.listReviewers()
      if (!alive.current || request !== reviewerRead.current) return
      setReviewers(rows); setReviewerId(rows[0]?.id)
    } catch (cause) {
      if (alive.current && request === reviewerRead.current) setError(apiErrorMessage(cause, '复核者列表读取失败，请重试。'))
    } finally { if (alive.current && request === reviewerRead.current) setLoading(false) }
  }

  async function submit() {
    if (busy.current || reviewerId == null) return
    busy.current = true; setSubmitting(true); setError('')
    try {
      const task = await api.submitReview(code, reviewerId)
      if (!alive.current) return
      onSubmitted(task); setOpen(false)
      message.success('已提交终审，等待复核者处理。')
    } catch (cause) {
      if (alive.current) setError(apiErrorMessage(cause, '提交终审未完成，请重试。'))
    } finally {
      busy.current = false
      if (alive.current) setSubmitting(false)
    }
  }

  return <>
    <Button aria-label="提交终审" type="primary" icon={<SendOutlined />} disabled={disabled} onClick={() => {
      setOpen(true); void loadReviewers()
    }}>提交终审</Button>
    <Modal title="提交终审" open={open} okText="确认提交" cancelText="取消"
      confirmLoading={submitting} okButtonProps={{ disabled: loading || reviewerId == null || disabled }}
      cancelButtonProps={{ disabled: submitting }} closable={!submitting} maskClosable={!submitting}
      onCancel={() => { if (!busy.current) { reviewerRead.current += 1; setOpen(false) } }} onOk={() => void submit()}>
      <p>选择复核者，提交当前任务的审核结果及回复邮件。</p>
      <Select aria-label="终审复核者" style={{ width: '100%' }} placeholder="请选择复核者"
        value={reviewerId} loading={loading} disabled={loading || submitting}
        options={reviewers.map(row => ({ value: row.id, label: row.display_name }))}
        onChange={setReviewerId} />
      {!loading && !error && !reviewers.length && <Alert style={{ marginTop: 12 }} type="info" showIcon
        message="暂无可选复核者，请稍后重试。" action={<Button onClick={() => void loadReviewers()}>重新读取</Button>} />}
      {error && <Alert style={{ marginTop: 12 }} type="error" showIcon message={error}
        action={!reviewers.length && <Button onClick={() => void loadReviewers()}>重新读取</Button>} />}
    </Modal>
  </>
}
