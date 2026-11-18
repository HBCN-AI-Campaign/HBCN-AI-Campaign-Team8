import { useState } from 'react'
import { Button, Collapse, Input, InputNumber, Select, Space, Tag, Typography } from 'antd'
import type { DocumentOut, ParsedField } from '@/types'
import { FieldRowsEditor, hasRowEditor } from './FieldRowsEditor'
import { RowEvidenceTable } from './RowEvidenceTable'
import { CandidateText } from './CandidateText'
import { fieldReview } from './fieldReview'
import { fieldValueText } from './fieldRowsText'

const fieldLabelFallbacks: Record<string, string> = {
  effective_terms: '生效条款', amount: '金额',
  latest_date: '最新日期', maturity_date: '到期日', interest_period: '利息期',
  commitment: '承诺内容', interest_rate: '贷款利率', disbursement_method: '放款方式',
}

/** Prefer the document role, then persisted labels and names for older receipts. */
export function savedFieldLabel(document: DocumentOut, key: string): string | null {
  if (document.type_code === 'PROFORMA_INVOICE' && key === 'payee_bank_country') return '贷款去向（收货国家）'
  const label = (document.fields?._parsing_current ?? document.fields?._parsing)?.fields?.[key]?.machine?.label
  if (typeof label === 'string' && label.trim() && label.trim() !== key) return label.trim()
  if (document.type_code === 'FACILITY_LETTER') {
    if (key === 'interest_rate') return '利率'
    if (key === 'disbursement_method') return '是否银行受托支付'
  }
  return fieldLabelFallbacks[key] ?? null
}

function fieldStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    accepted: '已识别', confirmed: '人工确认', verified: '系统已核对',
    unreadable: '不可读', conflict: '候选冲突', missing: '未识别', needs_review: '待核实',
  }
  return labels[status] ?? '状态未知'
}

export function FieldEvidenceEditor({ field, machineField, onChange, onConfirm, onLocate, onValidityChange }: {
  field: ParsedField
  machineField?: ParsedField
  onChange: (value: ParsedField['value']) => void
  onConfirm: (reason: string) => void
  onLocate?: (source: NonNullable<ParsedField['source']>) => void
  onValidityChange?: (valid: boolean) => void
}) {
  const [jsonDraft, setJsonDraft] = useState<string | null>(null)
  const [jsonError, setJsonError] = useState(false)
  const review = fieldReview(field, machineField)
  const pixelCorrected = field.candidates?.some(c => c.verification === 'blind_region_pixels' &&
    !c.superseded && Array.isArray(c.issues) && c.issues.length === 0)
  const incompleteIdentifier = field.issues?.includes('IDENTIFIER_SOURCE_INCOMPLETE') || field.candidates?.some(c =>
    !c.superseded && Array.isArray(c.issues) && c.issues.includes('IDENTIFIER_SOURCE_INCOMPLETE'))
  const editableRows = field.value == null || (Array.isArray(field.value)
    && field.value.every(row => row !== null && typeof row === 'object' && !Array.isArray(row)))
  return <Space direction="vertical" style={{ width: '100%' }}>
    {field.kind === 'json' && hasRowEditor(field.key) && editableRows ? <FieldRowsEditor fieldKey={field.key} label={field.label}
      value={field.value as Record<string, unknown>[] | null} onChange={onChange} />
      : field.kind === 'json' ? <div>
      <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{fieldValueText(field.key, field.value)}</Typography.Paragraph>
      <details style={{ width: '100%' }}>
        <summary>高级结构化编辑</summary>
        <Input.TextArea aria-label={`${field.label}明细`} rows={3} status={jsonError ? 'error' : undefined}
          value={jsonDraft ?? JSON.stringify(field.value ?? [], null, 2)} onChange={event => {
            const text = event.target.value
            setJsonDraft(text)
            try {
              const rows: unknown = JSON.parse(text)
              if (!Array.isArray(rows) || !rows.every(row => typeof row === 'object' && row !== null && !Array.isArray(row))) throw Error()
              onChange(rows as Record<string, unknown>[])
              setJsonError(false); onValidityChange?.(true)
            } catch {
              // A transient draft error must never clear the last valid value.
              setJsonError(true); onValidityChange?.(false)
            }
          }} />
        <Button size="small" onClick={() => { setJsonDraft(null); setJsonError(false); onValidityChange?.(true) }}>放弃未完成编辑</Button>
      </details>
      {jsonError && <Typography.Text type="danger">明细格式有误，原值已保留；请修正或放弃未完成编辑后提交。</Typography.Text>}
    </div> : field.value !== null && typeof field.value === 'object' && !Array.isArray(field.value) ? <div>
      <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{fieldValueText(field.key, field.value)}</Typography.Paragraph>
      <details><summary>原始结构（只读）</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(field.value, null, 2)}</pre></details>
    </div> : field.choices?.length ? <Select aria-label={field.label} allowClear
      placeholder="对照原件选择有效选项" value={field.value == null ? undefined : String(field.value)}
      options={field.choices.map(value => ({ value, label: value }))}
      style={{ width: '100%' }} onChange={value => onChange(value ?? null)} />
      : field.kind === 'list' ? <Select mode="tags" aria-label={field.label}
      value={(field.value as string[]) ?? []} style={{ width: '100%' }} onChange={onChange} />
      : field.kind === 'currency' || field.kind === 'number' ? <InputNumber<string>
        stringMode controls={false} aria-label={field.label}
        value={field.value == null ? null : String(field.value)} style={{ width: '100%' }} onChange={onChange} />
        : <Input.TextArea aria-label={field.label} autoSize={{ minRows: 2, maxRows: 12 }}
          style={{ fontSize: 13, lineHeight: 1.7, wordBreak: 'break-word' }}
          value={field.value == null ? '' : String(field.value)} onChange={e => onChange(e.target.value)} />}
    <Space>
      <Tag color={review.color}>{review.label}</Tag>
      {field.value_origin && <Tag>{({ code: '代码', ai: 'AI', human: '人工', unknown: '来源未知' })[field.value_origin] ?? '来源未知'}</Tag>}
      {field.verification_status && <Tag>核实状态：{fieldStatusLabel(field.verification_status)}</Tag>}
      {review.edited && machineField && <Button size="small" aria-label={`恢复${field.label}识别值`} onClick={() => {
        setJsonDraft(null); setJsonError(false); onValidityChange?.(true)
        onChange(machineField.value); onConfirm('')
      }}>恢复识别值</Button>}
      {field.required && <Typography.Text type="secondary">业务必需</Typography.Text>}
      {pixelCorrected && <Tag color="blue">局部图像纠错</Tag>}
    </Space>
    {field.reason && <Typography.Text>{field.reason}</Typography.Text>}
    {field.reminder && <Typography.Text type="warning">提醒：{Array.isArray(field.reminder) ? field.reminder.join('；') : field.reminder}</Typography.Text>}
    {incompleteIdentifier && <Typography.Text type="warning">
      当前候选缺少完整的{field.label}原文依据，请对照原件核实。
    </Typography.Text>}
    <Input aria-label={`${field.label}核实说明`} placeholder="核实说明（可空；保存会记录操作者与修改）"
      value={field.confirmation_reason ?? ''} onChange={e => onConfirm(e.target.value)} />
    {!!field.row_results?.length && <Collapse size="small" items={[{
      key: 'rows', label: `逐格原文与候选明细（${field.row_results.length}行）`,
      children: <RowEvidenceTable field={field} onLocate={onLocate} onAdopt={onChange} />,
    }]} />}
    {!!field.candidates?.length && <Collapse size="small" items={[{
      key: 'evidence', label: `原始候选与依据（${field.candidates.length}）`,
      children: field.candidates.map((c, i) => <div key={i} style={{ marginBottom: 8 }}>
        {typeof c.raw_value === 'string'
          ? <CandidateText text={c.raw_value} />
          : <Typography.Text>未读取到确定值</Typography.Text>}
        {c.verification === 'blind_region_pixels' && c.pixel_evidence != null && typeof c.pixel_evidence === 'object' &&
          'anchor_text' in c.pixel_evidence && <div><Typography.Text type="secondary">
            OCR原文：{String(c.pixel_evidence.anchor_text)}；本候选来自局部原图转录。
          </Typography.Text></div>}
        <div><Typography.Text type="secondary">{typeof c.reason === 'string' ? c.reason : ''}</Typography.Text></div>
      </div>),
    }]} />}
  </Space>
}
