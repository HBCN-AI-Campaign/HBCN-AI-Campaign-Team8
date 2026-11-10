import { useState } from 'react'
import { Alert, Button, Checkbox, Input, Modal, Space } from 'antd'
import type { TaskMailContent } from './taskMailTypes'
import './OutlookSendDemo.css'

export interface OutlookDemoAttachment { id: string; name: string }
interface Props {
  content: TaskMailContent
  senderEmail?: string
  attachments?: OutlookDemoAttachment[]
  disabled?: boolean
}

export default function OutlookSendDemo({ content, senderEmail = '', attachments = [], disabled }: Props) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState(content)
  const [sender, setSender] = useState(senderEmail)
  const [selected, setSelected] = useState<string[]>([])
  const [sent, setSent] = useState(false)
  const edit = (key: keyof TaskMailContent, value: string) => setDraft(previous => ({ ...previous, [key]: value }))
  const show = () => {
    setDraft({ ...content }); setSender(senderEmail); setSelected([]); setSent(false); setOpen(true)
  }
  return <>
    <Button disabled={disabled} onClick={show}>通过 Outlook 发送</Button>
    <Modal title="通过 Outlook 发送（演示）" open={open} onCancel={() => setOpen(false)}
      width="min(760px, 94vw)" footer={<Space>
        <Button onClick={() => setOpen(false)}>{sent ? '关闭' : '取消'}</Button>
        {!sent && <Button type="primary" onClick={() => setSent(true)}>模拟发送</Button>}
      </Space>} styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}>
      <div className="outlook-send-demo">
        <Alert type="info" showIcon message="仅前端演示，不会实际外发邮件。" description="此处修改不会保存到正式稿，也不会改变审核或归档状态。" />
        {sent ? <Alert type="success" showIcon message="演示完成，邮件未实际发送。"
          description={`已模拟提交当前邮件，选择 ${selected.length} 份材料；未连接 Outlook。`} /> : <>
          <label>公司发件人<Input aria-label="Outlook演示公司发件人" value={sender}
            placeholder="填写公司邮箱（仅用于演示）" onChange={event => setSender(event.target.value)} /></label>
          <label>收件人<Input aria-label="Outlook演示收件人" value={draft.recipient}
            placeholder="填写相关收件人" onChange={event => edit('recipient', event.target.value)} /></label>
          <label>主题<Input aria-label="Outlook演示主题" value={draft.subject} onChange={event => edit('subject', event.target.value)} /></label>
          <label>正文<Input.TextArea aria-label="Outlook演示正文" value={draft.body} autoSize={{ minRows: 8, maxRows: 16 }}
            onChange={event => edit('body', event.target.value)} /></label>
          <section aria-label="Outlook演示附件"><p>可选现有材料（仅模拟附加）</p>
            {attachments.length ? <Checkbox.Group value={selected} onChange={values => setSelected(values.map(String))}
              options={attachments.map(item => ({ label: item.name, value: item.id }))} />
              : <span className="outlook-send-demo-muted">暂无可用附件</span>}
          </section>
        </>}
      </div>
    </Modal>
  </>
}
