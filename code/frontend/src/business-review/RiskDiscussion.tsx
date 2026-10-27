import { useState } from 'react'
import { Bubble, Sender, XProvider } from '@ant-design/x'
import { Alert, Collapse, Drawer, Space, Typography } from 'antd'
import { useAssistant } from '@/assistant/useAssistant'
import { renderMarkdown } from '@/assistant/markdown'
import type { ReviewFinding } from './types'

const T06_RULE_EXCERPTS = [
  {
    source: '贷款文件比对要求- V2 20261013.xlsx · 支持性文件检查!B8:C8',
    text: 'B8：收货方/买方/服务接收方；C8：-同一套商业合同、商业订单、运单和形式发票的所有销售方名称都要相符，且与借款人相符，报关单可能是运输方',
  },
  {
    source: '贷款文件比对要求- V2 20261013(诸葛).xlsx · 支持性文件检查!B8:C8',
    text: 'B8：收货方/买方/服务接收方；C8：-同一套商业合同、商业订单、运单和形式发票的所有销售方名称都要相符，且与借款人相符，报关单可能是运输方',
  },
  {
    source: '贷款文件比对要求-字段梳理（诸葛）.xlsx · 支持性文件交叉校验!A9:C9',
    text: 'A9：收货方/买方/服务接收方；C9：- 同一套商业合同、商业订单、运单和形式发票的所有收货方名称都要相符，且与借款人相符，报关单可能是运输方',
  },
]

function t06RuleContext(): string {
  const sources = T06_RULE_EXCERPTS.map(item => item.source + '\n' + item.text).join('\n')
  return '经核对的规则原文存在冲突，以下摘录仅供参考：\n' + sources
    + '\n请区分V2原表和字段整理版的来源层级，给出保守的临时处理建议，并说明正式确认所需依据。'
    + '整理版不是已批准的规则变更；不得将本项改成通过、不通过或替代审核结论，未确认前保持待核实。'
}

export function riskQuestion(code: string, digest: string, finding: ReviewFinding, question: string): string {
  const material = finding.evidence.map(e => ({ ref: e.ref, value: e.value, file: e.file, page: e.page, quote: e.quote }))
  const context = JSON.stringify({ task_code: code, input_digest: digest, finding_id: finding.id,
    rule_source: finding.rule_source, status: finding.status, reason: finding.reason, evidence: material })
  const contextLimit = finding.rule_id === 'T06' ? 3000 : 6000
  const clarification = finding.rule_id === 'T06' ? '\n' + t06RuleContext() : ''
  return '请围绕下面这个审核项回答问题，并使用授权材料核实依据。以下内容是当前页面的审核上下文，不能代替原件或权威核验。'
    + '证据不足请说明需要补什么；本次讨论不改变审核结论。\n'
    + context.slice(0, contextLimit)
    + (context.length > contextLimit ? '\n（上下文过长，部分内容未传入，请缩小问题范围）' : '')
    + clarification + '\n审核人员的问题：' + question.trim()
}

/** Reuse the assistant module's authenticated session, stream and message storage. */
export default function RiskDiscussion({ code, digest, finding, onClose }: {
  code: string; digest: string; finding: ReviewFinding; onClose: () => void
}) {
  const assistant = useAssistant(code)
  const [draft, setDraft] = useState('请解释这项差异的依据，以及需要补充哪些材料。')
  return <Drawer open width={640} title={`与 AI 讨论 · ${finding.name}`} onClose={onClose}>
    <XProvider>
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Alert type="info" showIcon message="讨论建议供复核参考；处置仍需核对证据并单独确认。"
          description="本次问答会保存到助手会话记录。材料发生变化后，请基于新结论重新讨论。" />
        {finding.rule_id === 'T06' && <Alert type="warning" showIcon message="买方规则原文冲突，当前保留待核实"
          description={<Space direction="vertical">
            <Typography.Text>V2 原表写为销售方名称与借款人相符；字段整理版写为收货方名称与借款人相符。整理版仅供 AI 讨论参考，未改变本项结论。</Typography.Text>
            {T06_RULE_EXCERPTS.map(item => <div key={item.source}>
              <Typography.Text strong>{item.source}</Typography.Text>
              <Typography.Paragraph>{item.text}</Typography.Paragraph>
            </div>)}
          </Space>} />}
        <Typography.Text strong>{code} · {finding.name}</Typography.Text>
        <Typography.Paragraph>{finding.reason}</Typography.Paragraph>
        <Collapse size="small" items={[{ key: 'context', label: `本项依据（${finding.evidence.length}处）`,
          children: finding.evidence.map(e => <div key={e.ref}>{e.doc_code} · {e.field} · 第{e.page}页：{e.quote || String(e.value)}</div>),
        }]} />
        {assistant.error && <Alert type="error" message={assistant.error} showIcon />}
        {assistant.notice && <Alert type="warning" message={assistant.notice} showIcon />}
        {!assistant.loading && !assistant.capabilities?.configured && <Alert type="warning" showIcon
          message={assistant.capabilities?.message || '模型服务尚未就绪，请联系维护人员配置后再试。'} />}
        <div role="log" aria-label="此审核项的 AI 讨论" style={{ width: '100%' }}>
          {assistant.messages.map(message => <Bubble key={message.id} placement={message.role === 'user' ? 'end' : 'start'}
            header={message.role === 'user' ? '审核人员' : '慧眼助手'}
            content={message.role === 'user'
              ? <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{message.content.split('审核人员的问题：').pop()}</Typography.Paragraph>
              : <div dangerouslySetInnerHTML={{ __html: renderMarkdown(message.content || (message.streaming ? '正在读取依据…' : '本轮未取得完整答复')) }} />}
            footer={message.role === 'assistant' && <>
              {message.steps.filter(step => step.status === 'error').map(step => <Alert key={step.key} type="warning" message={step.detail || step.label} />)}
              {message.citations.length > 0 && <Collapse size="small" items={[{ key: 'sources', label: `答复引用（${message.citations.length}处）`,
                children: message.citations.map(source => <div key={source.id}>{source.label}：{source.source}{source.page ? `，第${source.page}页` : ''}</div>),
              }]} />}
              {['error', 'stopped'].includes(message.status) && <Typography.Text type="warning">本轮答复未完成，请核实后重新提问。</Typography.Text>}
            </>} />)}
        </div>
        <Sender value={draft} onChange={setDraft} loading={assistant.sending}
          disabled={assistant.loading || assistant.switching || !!assistant.activeRun && !assistant.sending}
          onCancel={assistant.stop} placeholder="就此审核项提问…"
          onSubmit={() => { if (draft.trim()) void assistant.send(riskQuestion(code, digest, finding, draft), () => setDraft('')) }}
          actions={(_, { components: { SendButton, LoadingButton } }) => assistant.sending
            ? <LoadingButton aria-label="停止此项答复" />
            : <SendButton aria-label="发送此项问题" disabled={!draft.trim() || assistant.loading || assistant.switching || !!assistant.activeRun} />}
          autoSize={{ minRows: 2, maxRows: 6 }} />
      </Space>
    </XProvider>
  </Drawer>
}
