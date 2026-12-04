import { useMemo, useRef, useState } from 'react'
import { typeLabel, isDebugMode } from '@/utils'
import { Alert, Button, Collapse, Empty, Input, Radio, Tag, Tooltip, Typography } from 'antd'
import { CheckCircleFilled, ExclamationCircleFilled } from '@ant-design/icons'
import type { DocumentOut, FieldSource, ParsedCandidate, ParsedField } from '@/types'
import { FieldRowsEditor, hasRowEditor, rowLabels } from '@/parsing/FieldRowsEditor'
import { fieldValueText } from '@/parsing/fieldRowsText'
import { savedFieldLabel } from '@/parsing/FieldEvidenceEditor'
import { goodsFieldSummary } from '@/parsing/goodsFieldSummary'
import { reviewEvidenceRows, validReviewLocation } from './reviewEvidence'
import './ParsingEvidencePanel.css'

interface FieldAudit {
  value?: unknown
  value_origin?: 'code' | 'ai' | 'human' | 'unknown'
  reason?: string | null
  reminder?: string | string[] | null
  confidence?: number | null
  evidence_refs?: unknown[]
  machine?: ParsedField
  final_value?: unknown
  suggested_value?: unknown
  effective_value?: unknown
  verification_status?: string
  status?: string
  confirmation_reason?: string | null
}

export interface FieldRow {
  key: string
  document: DocumentOut
  label: string
  status: string
  value: unknown
  effectiveValue: unknown
  hasWorkingValue: boolean
  suggestedValue: unknown
  source: FieldSource | null
  sourceLabel: string
  confidence: number | null
  machine: ParsedField
  audit: FieldAudit
  candidates: string[]
  issues: string[]
}

interface Props {
  documents: DocumentOut[]
  onLocate: (source: FieldSource) => void
  /** In the split reader, selecting a field also moves the original in place. */
  locateOnSelect?: boolean
  onRelatedReview?: (document: DocumentOut, row: FieldRow) => void
  onBrowseDocument?: (docCode: string) => void
  /** 就地改过值后提交：保存新值并按原口径重新核对。返回 Promise 时面板会在落定后清掉草稿。 */
  onSaveField?: (document: DocumentOut, row: FieldRow, value: unknown) => Promise<void> | void
  onConfirmField?: (document: DocumentOut, row: FieldRow) => Promise<void> | void
}

const issueLabels: Record<string, string> = {
  OCR_REQUEST_FAILED: '本次文字识别请求失败，这份材料需要重试',
  SEMANTIC_REQUEST_FAILED: '文字已识别，但业务字段整理请求失败，需要重试字段提取',
  VISION_IMAGE_NOT_AUTHORIZED: '尚未启用原件图像核实，相关字段保留待核实',
  LOW_OCR_SCORE: 'OCR 识别置信度较低，需核对原件',
  EVIDENCE_BBOX_MISSING: '缺少原文坐标，无法定位',
  INVALID_EVIDENCE_COORDINATES: '原文坐标无效，无法定位',
  CONFLICTING_VALUES: '识别到互相冲突的值',
  EVIDENCE_MISSING_OR_UNKNOWN: '缺少可核验的原文证据',
  EVIDENCE_SPANS_MULTIPLE_PAGES: '证据跨越多个页面',
  IMAGE_REQUEST_DISABLED: '图像复核未执行',
  INVALID_FIELD_TYPE: '识别结果格式不符合字段要求',
  NO_VALUE: '未识别到字段值',
  PIXEL_VERIFICATION_REQUIRED: '需要查看原件图像核实',
  RAW_VALUE_NOT_GROUNDED: '候选原文尚未得到证据支持',
  ROW_CELL_NOT_GROUNDED: '表格单元格缺少可核验依据',
  SELECTION_NOT_CONFIRMED: '候选值尚未确认',
  STRUCTURE_NOT_FOUND: '未找到所需单据结构',
  TERMS_MARGIN_REVIEW_REQUIRED: '条款或裕度需要人工复核',
  VALUE_SOURCE_MISMATCH: '识别值与原文位置不一致',
  VISUAL_AMBIGUOUS: '图像识别结果不明确',
  VISUAL_REVIEW_REQUIRED: '需要人工查看原件确认',
}

function documentIssues(document: DocumentOut): string[] {
  const parsing = document.fields?._parsing_current ?? document.fields?._parsing
  const errors: unknown = parsing?.document_errors
  if (!Array.isArray(errors)) return []
  return [...new Set(errors.map((error: unknown) => {
    const code = typeof error === 'string' ? error : (error as { code?: string } | null)?.code
    return code ? (issueLabels[code] ?? '该材料存在尚未完成的解析检查，请查看诊断详情') : '解析存在未核验问题'
  }))]
}

const statusLabels: Record<string, string> = {
  verified: '系统已核对',
  unreadable: '不可读',
  accepted: '已识别',
  confirmed: '人工确认',
  absent_in_source: '原件无此项',
  masked_in_source: '原件遮挡',
  conflict: '候选冲突',
  missing: '未识别',
  needs_review: '待核实',
}

function textValue(value: unknown): string {
  if (value == null || value === '') return '未识别'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  // 行字段按业务员能读的清单呈现，不把内部行结构直接摊在这里。
  return fieldValueText(undefined, value)
}

/** 核对通过的状态。`accepted` 是规则/AI 采信，`confirmed` 是人工确认，`verified` 是系统核对。 */
const PASSED_STATUSES = ['accepted', 'confirmed', 'verified']

export function needsReview(row: FieldRow): boolean {
  return !PASSED_STATUSES.includes(row.status)
}

/** 待核查里按"要不要去找原件"排前后：空值/不可读要翻原件，冲突和普通待核实多半看一眼就能定。 */
const PENDING_ORDER: Record<string, number> = { missing: 0, unreadable: 0, conflict: 1 }

function pendingRank(row: FieldRow): number {
  return PENDING_ORDER[row.status] ?? 2
}

/** 字段的原文坐标：人工改过的字段以人工保存的来源为准，改动过但没留坐标的不再回退到机器坐标。 */
function rowSource(row: FieldRow): FieldSource | null {
  return row.source
}

function locateTarget(row: FieldRow, source: FieldSource) {
  return {
    ...source,
    doc_id: source.doc_id ?? row.document.id,
    doc_code: source.doc_code ?? row.document.doc_code,
    type_code: source.type_code ?? row.document.type_code,
    field_key: row.key,
    pdf_file: source.pdf_file ?? row.document.pdf_file,
  }
}

function evidenceDocument(source: FieldSource | null | undefined, row: FieldRow, documents: DocumentOut[]) {
  if (source?.doc_id == null && !source?.doc_code) return row.document
  const matches = documents.filter(document => (source.doc_id == null || source.doc_id === document.id)
    && (!source.doc_code || source.doc_code === document.doc_code))
  return matches.length === 1 ? matches[0] : undefined
}

type CandidateWithEvidence = ParsedCandidate & { evidence?: unknown; evidence_refs?: unknown }

function candidateEvidence(candidate: CandidateWithEvidence, row: FieldRow, documents: DocumentOut[]) {
  const value = candidate.raw_value?.trim() || (candidate.value == null ? '' : textValue(candidate.value))
  const refs = candidate.evidence ?? candidate.evidence_refs ?? []
  const referenceRows = Array.isArray(refs) ? refs : []
  const evidence = reviewEvidenceRows(referenceRows, documents).map((evidenceRow, index) => {
    const reference = referenceRows[index]
    const record = reference && typeof reference === 'object' ? reference as Record<string, unknown> : null
    const rawSource = record?.source && typeof record.source === 'object'
      ? record.source as Record<string, unknown> : record
    const docCode = typeof record?.doc_code === 'string' ? record.doc_code
      : typeof rawSource?.doc_code === 'string' ? rawSource.doc_code : evidenceRow.source?.doc_code
    const source = evidenceRow.source ? {
      ...evidenceRow.source,
      doc_code: evidenceRow.source.doc_code ?? docCode,
      doc_id: evidenceRow.source.doc_id ?? (typeof record?.doc_id === 'number' ? record.doc_id : undefined),
      citation_status: record?.citation_status ?? rawSource?.citation_status,
      citation_note: record?.citation_note ?? rawSource?.citation_note,
    } as FieldSource & { citation_status?: string; citation_note?: string } : null
    if (source) {
      source.pdf_file ??= evidenceDocument(source, row, documents)?.pdf_file
      // Only this verified reference can supply its literal quote; a field's
      // normalized working value is never a replacement for the original text.
      if (!source.quote && source.citation_status === 'verified') {
        const quote = record?.text ?? record?.quote
        if (typeof quote === 'string') source.quote = quote
      }
    }
    return { ...evidenceRow, source, text: typeof record?.text === 'string' ? record.text
      : typeof record?.quote === 'string' ? record.quote : evidenceRow.text }
  })
  return { value, evidence }
}

/** 状态标签：谁核对的、到什么程度。待核查与已核对共用一套措辞，
 *  免得同一份材料在两个位置给出两种说法（尤其是别把 AI 核对说成人工确认）。
 *
 *  文案控制在 4 个字以内，好让这一列宽度固定、右对齐后成一竖条。 */
function StatusTag({ row }: { row: FieldRow }) {
  const goods = goodsFieldSummary(row.document, row.key, row.value, row.status)
  const autoAdopted = row.status === 'accepted' && row.machine.adoption_basis === 'auto_basic_field'
  const hint = autoAdopted
    ? '规则自动采信：原文可核、格式可过、无互相矛盾，所以直接落表，未经人工确认。可以直接修改，改动会留痕；真出错由后续规则和跨单据比对发现。'
    : row.status === 'accepted'
      ? '解析器认出这个值并采信（原文可核、无矛盾），这不等于人工确认，也不等于业务规则通过或最终批准。可以直接修改，改动会留痕。'
      : row.status === 'verified'
        ? '这是系统对字段的核对结果，不代表人工确认、业务规则通过或最终批准。'
        : undefined
  return (
    <Tooltip title={hint}>
      <Tag color={goods ? 'processing' : PASSED_STATUSES.includes(row.status) ? 'success' : 'warning'}>
        {goods ? goods.partial ? '部分识别' : '明细有值' : autoAdopted ? '自动采信'
          : row.status === 'verified' && row.sourceLabel === 'AI' ? 'AI已核对' : statusLabels[row.status] ?? row.status}
      </Tag>
    </Tooltip>
  )
}

/** Actual saved origin and self-reported confidence are visible independently
 *  from verification status. Confidence is not measured extraction accuracy. */
function SourceNote({ row }: { row: FieldRow }) {
  return (
    <Tooltip title={row.sourceLabel === 'AI'
      ? '模型自报的识别置信程度，未经标注集统计验证，不是实测正确率，也不代表人工确认。'
      : row.sourceLabel === '人工保存'
        ? '存在登录账号保存记录（可能为同值保存）；这项记录不代表已执行人工核实，是否确认以状态框为准。'
        : '识别来源自报的置信程度，不是实测正确率，也不代表人工确认。'}>
      <Typography.Text type="secondary"><span className="field-source-method">{row.sourceLabel}</span>
        {row.confidence != null && <span>识别置信度 {(row.confidence * 100).toFixed(0)}%</span>}</Typography.Text>
    </Tooltip>
  )
}

/** 草稿绑定材料原件与字段；同 id 替换文件后不沿用旧原件的未保存值。 */
function draftKey(row: FieldRow): string {
  return JSON.stringify([row.document.id, row.document.pdf_file ?? '', row.key])
}

/**
 * 当前值就地编辑：看到的就是改的，不再另开弹窗。
 *
 * 以前"修改"弹窗里放的是文件里的原始值（行字段就是一段 JSON），而列表里显示的是整理成
 * 业务员能读的清单——两边对不上，改起来也不知道自己在改什么。现在统一：格子里看到什么，
 * 改的就是什么。行字段（授信段、借款人、分配表）改成逐行表格编辑，因为人话清单反解不回数组，
 * 硬按文本改会把结构改坏。
 */
function FieldValueEditor({ row, value, onChange }: {
  row: FieldRow
  value: unknown
  onChange: (next: unknown) => void
}) {
  if (value == null || typeof value !== 'object') {
    return (
      <Input.TextArea
        aria-label={`${row.label} 当前值`}
        // 高度跟着值走、由外层框封顶滚动，不用 maxRows 截断（那会出现两层滚动条）。
        autoSize={{ minRows: 1 }}
        style={{ fontSize: 13, lineHeight: 1.7 }}
        value={value == null ? '' : String(value)}
        onChange={event => onChange(event.target.value)}
      />
    )
  }
  const rows = Array.isArray(value) ? value : []
  // 登记过行结构的字段（授信段、借款人、分配表…）用逐行表格改，字段名和金额分得清楚。
  // 核对面板里表格不分页：值框自己就封顶滚动，再挂一个分页器等于框里套框。
  const hiddenEditorKeys = new Set(['block_ids', 'raw_values', 'cell_sources', '__uiRowKey'])
  const editableRows = Array.isArray(value) && rows.every(item => item && typeof item === 'object' && !Array.isArray(item)
    && Object.entries(item).every(([key, cell]) => hiddenEditorKeys.has(key)
      || (key in rowLabels && (cell == null || typeof cell !== 'object'))))
  if (hasRowEditor(row.key) && editableRows) {
    return <FieldRowsEditor fieldKey={row.key} label={row.label} pagination={false} hint={false}
      value={rows as Record<string, unknown>[]} onChange={onChange} />
  }
  // 简单列表（如「可提用币种」这类一行一个值的）：一行一个，按行拆。
  if (Array.isArray(value) && rows.every(item => item == null || typeof item !== 'object')) {
    return (
      <Input.TextArea
        aria-label={`${row.label} 当前值`}
        // 高度跟着值走、由外层框封顶滚动，不用 maxRows 截断（那会出现两层滚动条）。
        autoSize={{ minRows: 1 }}
        style={{ fontSize: 13, lineHeight: 1.7 }}
        placeholder="一行一个值"
        value={rows.map(item => (item == null ? '' : String(item))).join('\n')}
        onChange={event => onChange(event.target.value.split('\n')
          .map(line => line.trim()).filter(Boolean))}
      />
    )
  }
  // 不支持的结构只读展示；保留原始值，不能把阅读文本或 JSON 当成编辑值保存。
  // 业务默认只给人话摘要（fieldValueText）；原始 JSON 属调试信息，仅调试模式显示，
  // 与候选级「高级详情」的收敛口径一致，避免结构化字段值里突然冒出一坨 JSON。
  return (
    <div>
      <div style={{ whiteSpace: 'pre-wrap' }}>{fieldValueText(row.key, value)}</div>
      {isDebugMode() && <details><summary>高级详情（调试）</summary><pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, margin: 0 }}>
        {JSON.stringify(value, null, 2)}
      </pre></details>}
    </div>
  )
}

/**
 * 一条字段。待核查和已核对**共用这一个组件**，区别只有两处：
 *   - 图标：待核查是橙色感叹号，已核对是绿色对勾；
 *   - 底色：待核查一行极淡米色，方便扫的时候知道该看哪块。
 *
 * 两区都是**默认折叠成一行，点开才展开**：20 个字段全展开就成了一面墙，
 * 反而看不出还剩几项没核。
 *
 * 展开后只放三样东西，从上到下：
 *   1. 落表的值框——高度跟着值走，封顶 168px，超过就在框里滚（一行值不该占满一整个大框）；
 *   2. 值框右边显示已保存页码、定位状态与「查看原文」；
 *   3. 框下面一段判定说明（AI 为什么这么判），右下角一个确认。
 *
 * 候选原文单独只读展示；选择候选不会直接改字段，确认仍通过原有保存动作。
 */
function FieldRowItem({ row, value, dirty, canSave, canConfirm, saving, blocked, error, onDraft, onCommit, onLocate, locateOnSelect, onRelatedReview, documents }: {
  row: FieldRow
  value: unknown
  dirty: boolean
  canSave: boolean
  canConfirm: boolean
  saving: boolean
  blocked: boolean
  error?: string
  onDraft: (next: unknown) => void
  onCommit: () => void
  onLocate: (source: FieldSource) => void
  locateOnSelect?: boolean
  onRelatedReview?: (document: DocumentOut, row: FieldRow) => void
  documents: DocumentOut[]
}) {
  const [open, setOpen] = useState(false)
  const pending = needsReview(row)
  const empty = value == null || value === ''
  const goods = goodsFieldSummary(row.document, row.key, value, row.status)
  const flat = fieldValueText(row.key, value)
  const summary = goods?.text ?? (empty ? '（空）' : flat)
  // 展开后只放两样：落表的值框、下面一段判定说明。
  // 判定说明 = 判定原因 + 提醒（模型给的两段解释拼成一段），都没有时才回落到未核实原因码，
  // 免得这一块空着让人以为"没问题"。不去堆标签，业务员看一段话就够。
  const reason = row.audit.reason?.trim() ?? ''
  const reminder = Array.isArray(row.audit.reminder)
    ? row.audit.reminder.join('；')
    : (row.audit.reminder ?? '').trim()
  const explain = [reason, reminder].filter(Boolean).join(' ')
    || row.issues.map(issue => issueLabels[issue] ?? '').filter(Boolean).join('；')
  const source = rowSource(row)
  // 候选数组保留了全部历史（多轮重试、多来源、跨页证据）用于审计，后端约定按 superseded 过滤。
  // 这里和 CreateTaskView／FieldEvidenceEditor 一样只展示活跃候选，否则会出现「候选（32）」这种历史堆积。
  // 另外，解析引擎对授信函逐页 ×（OCR+视觉）扫描，每页每法都留一个候选用于审计；绝大多数是
  // 「本页未见该字段」的空占位（value/raw_value/normalized_value 全空且无 evidence），对初审
  // 人员是纯噪音（曾出现「候选（36）」其实只有 3 个真命中）。这里只展示有实际原文或证据的候选。
  const candidates = ((row.machine.candidates ?? []) as CandidateWithEvidence[])
    .filter(candidate => !candidate.superseded)
    .filter(candidate => {
      const hasValue = [candidate.raw_value, candidate.value, candidate.normalized_value]
        .some(value => value != null && String(value).trim() !== '')
      const refs = (candidate.evidence ?? candidate.evidence_refs)
      const hasEvidence = Array.isArray(refs) && refs.length > 0
      return hasValue || hasEvidence
    })
  return (
    <div className={`field-row${pending ? ' field-row-pending' : ''}`}>
      <button type="button" className="field-row-head" aria-expanded={open}
        aria-label={`${row.label} ${open ? '收起' : '展开'}`} onClick={() => {
          setOpen(!open)
          if (locateOnSelect && row.document.pdf_file) onLocate(locateTarget(row, source ?? {} as FieldSource))
        }}>
        {pending
          ? <ExclamationCircleFilled style={{ color: 'var(--amber)' }} />
          : <CheckCircleFilled style={{ color: 'var(--green)' }} />}
        <span className="field-row-label" title={row.label}>{row.label}</span>
        <span className={`field-row-value${empty && !goods ? ' field-row-value-empty' : ''}`} title={summary}>{summary}</span>
        {dirty && <Tag color="processing" className="field-row-dirty">待保存</Tag>}
        <span className="field-row-status"><StatusTag row={row} /></span>
        <span className="field-row-source"><SourceNote row={row} /></span>
        <span className="field-row-toggle">{open ? '收起' : '展开'}</span>
      </button>
      {open && (
        <div className="field-row-body">
          {/* 左边是落表的框（值就是落表的值），右边固定一小块放"去哪看原件"。
              两块并排，值再长也不会把定位按钮挤到看不见的地方。 */}
          <div className="field-row-main">
            <div className="field-row-value-box">
              {goods && <Typography.Text type="secondary">{goods.text}；概要未填单值，请按货物明细逐项核对。</Typography.Text>}
              {/* 空值也是合法结果（例如"汇款附言为空"），所以空着也要能填，不能显示成只读文字。 */}
              {canSave ? <FieldValueEditor row={row} value={value} onChange={onDraft} />
                : !goods && <div style={{ whiteSpace: 'pre-wrap' }}>{fieldValueText(row.key, value) || '（空）'}</div>}
            </div>
            <div className="field-row-locate">
              {source?.page != null && Number.isInteger(source.page) && source.page > 0 && <span className="field-row-locate-note">第 {source.page} 页</span>}
              {row.document.pdf_file && <span className="field-row-locate-note">{validLocator(source) ? '已保存原文区域' : '位置待核实'}</span>}
              {row.document.pdf_file && <Button size="small" block
                onClick={() => onLocate(locateTarget(row, source ?? {} as FieldSource))}>查看原文</Button>}
              {!validLocator(source) && !row.document.pdf_file
                && <span className="field-row-locate-note">无原件</span>}
            </div>
          </div>
          {candidates.length > 0 && <Collapse size="small" items={[{
            key: 'candidates',
            label: `候选原文与来源（${candidates.length}）`,
            children: <div className="field-row-candidates">
              {candidates.map((candidate, index) => {
                const detail = candidateEvidence(candidate, row, documents)
                // 同一候选的 evidence 是被切碎的连续原文，合并成一段显示：一段文字、一个复制、一个定位入口。
                const mergedText = detail.evidence.map(evidence => evidence.text).filter(Boolean).join('\n')
                // 定位入口优先用可精确画框的片段，退而求其次用任意能打开原件的片段。
                const locatable = detail.evidence.find(evidence => {
                  const source = evidence.source as (FieldSource & { citation_status?: string }) | null
                  if (source?.citation_status !== 'verified') return false
                  return validReviewLocation(source)
                }) ?? detail.evidence.find(evidence => {
                  return Boolean(evidence.source?.pdf_file)
                })
                const anchorSource = locatable?.source as (FieldSource & { citation_status?: string }) | null
                const anchorDoc = evidenceDocument(anchorSource, row, documents)
                const anchorVerified = anchorSource?.citation_status === 'verified'
                const anchorLocation: FieldSource = {
                  ...(anchorVerified ? anchorSource : {}),
                  doc_id: anchorSource?.doc_id ?? anchorDoc?.id,
                  doc_code: anchorSource?.doc_code ?? anchorDoc?.doc_code,
                  type_code: anchorSource?.type_code ?? anchorDoc?.type_code,
                  pdf_file: anchorSource?.pdf_file ?? anchorDoc?.pdf_file,
                }
                const canOpen = Boolean(anchorLocation.pdf_file)
                const canLocate = anchorVerified && validReviewLocation(anchorLocation)
                // 只要有任意一条片段仍未核实，就在整段末尾统一提示一次，不逐行重复。
                const anyUnverified = detail.evidence.some(evidence =>
                  (evidence.source as (FieldSource & { citation_status?: string }) | null)?.citation_status !== 'verified')
                // 顶部 detail.value 若是带省略号的截断摘要，而下面已有完整拼接原文，就不再重复显示摘要。
                const valueIsTruncated = /\.{3}|…/.test(String(detail.value ?? ''))
                const showValue = Boolean(detail.value) && !(valueIsTruncated && mergedText)
                return <div className="field-row-candidate" key={`${row.key}-${index}`}>
                  <div className="field-row-candidate-head">
                    <Typography.Text strong>候选 {index + 1}</Typography.Text>
                    {candidate.method && <Typography.Text type="secondary">{sourceLabel({ method: candidate.method } as FieldSource)}</Typography.Text>}
                    {candidate.verification && <Tag>{statusLabels[candidate.verification] ?? '待核实'}</Tag>}
                  </div>
                  {showValue && <Typography.Paragraph copyable={{ text: detail.value }} style={{ whiteSpace: 'pre-wrap', marginBottom: 6 }}>
                    {detail.value}
                  </Typography.Paragraph>}
                  {candidate.reason && <Typography.Text type="secondary">{candidate.reason}</Typography.Text>}
                  {detail.evidence.length > 0 ? <div className="field-row-candidate-evidence">
                    {mergedText && <Typography.Paragraph copyable={{ text: mergedText }} style={{ whiteSpace: 'pre-wrap', marginBottom: 4 }}>
                      {mergedText}
                    </Typography.Paragraph>}
                    <div className="field-row-candidate-source">
                      <Typography.Text type="secondary">
                        {anchorDoc ? `${typeLabel(anchorDoc.type_code)}${canLocate && anchorLocation.page ? ` · 第 ${anchorLocation.page} 页` : ''}` : '未能对应到本任务原件'}
                        {anyUnverified && ' · 引用位置未核实'}
                      </Typography.Text>
                      {canOpen && <Button size="small" type="link" onClick={() => onLocate(anchorLocation)}>
                        查看原文
                      </Button>}
                    </div>
                  </div> : <Typography.Text type="secondary">此候选没有独立保存的原文引用位置。</Typography.Text>}
                </div>
              })}
            </div>,
          }]} />}
          {explain && <div className="field-row-reason">{explain}</div>}
          <div className="field-row-actions">
            {onRelatedReview && <Button size="small" onClick={() => onRelatedReview(row.document, row)}>查看相关核对</Button>}
            {(dirty && canSave || canConfirm) && <Button type="primary" size="small" onClick={onCommit} loading={saving} disabled={blocked}>
              {dirty && canSave ? canConfirm ? '保存并确认' : '保存' : '确认'}
            </Button>}
          </div>
          {error && <Typography.Text type="danger" role="alert">{error}</Typography.Text>}
        </div>
      )}
    </div>
  )
}

function sourceLabel(source: FieldSource | null): string {
  const method = String(source?.method ?? '').toLowerCase().trim()
  if (!method) return '来源未知'
  if (method === 'human' || method === 'manual' || method === 'reviewer' || method === 'human_confirmed') return '人工保存'
  if (new Set(['vision', 'vision_ocr', 'vision_records', 'vision_scoped_clauses', 'blind_region_pixels', 'llm']).has(method)) return 'AI'
  if (new Set(['native', 'pdfplumber_native_table', 'ocr_semantic', 'regional_ocr', 'textin_sdk', 'paddle_http']).has(method)
    || method.startsWith('registered_')) return 'OCR/代码'
  return '来源未知'
}

function validLocator(source: ParsedField['source']): source is NonNullable<ParsedField['source']> {
  const bbox = source?.bbox
  return Number.isInteger(source?.page) && (source?.page ?? 0) > 0
    && Array.isArray(bbox) && bbox.length === 4 && bbox.every(Number.isFinite)
    && bbox.every((value) => value >= 0 && value <= 1)
    && bbox[2] > bbox[0] && bbox[3] > bbox[1]
}

export function getRows(document: DocumentOut): FieldRow[] {
  const parsing = document.fields?._parsing_current ?? document.fields?._parsing
  const audit = parsing?.fields ?? {}
  if (typeof audit !== 'object' || Array.isArray(audit)) return []

  const keys = [...new Set([...Object.keys(audit), ...Object.keys(document.field_decisions ?? {})])]
  return keys.map((key) => {
    const fieldAudit: FieldAudit = audit[key] ?? {}
    const decision = document.field_decisions?.[key]
    const mergedAudit: FieldAudit = { ...fieldAudit, ...decision }
    const machine = {
      ...(fieldAudit.machine ?? { key, label: key, value: null, kind: 'text', confidence: 0 }),
      suggested_value: fieldAudit.machine?.suggested_value ?? decision?.suggested_value,
      effective_value: fieldAudit.machine?.effective_value ?? decision?.effective_value,
      verification_status: fieldAudit.machine?.verification_status ?? decision?.verification_status,
    } as ParsedField
    // Explicit value (including null/empty) belongs to the current version;
    // historical suggestions must not overwrite it.
    const valueKey = decision && (['working_value', 'effective_value', 'value'] as const)
      .find(key => Object.prototype.hasOwnProperty.call(decision, key))
    const hasWorkingValue = Boolean(valueKey)
    const effectiveValue = valueKey ? decision![valueKey]
      : mergedAudit.final_value ?? mergedAudit.effective_value ?? machine.effective_value
    const suggestedValue = mergedAudit.suggested_value ?? machine.suggested_value
    const edited = Array.isArray(document.fields?._field_edits)
      && document.fields._field_edits.some((edit: { field_key?: string }) => edit.field_key === key)
    const source: FieldSource | null = edited ? document.field_sources?.[key] ?? null : decision
      ? decision.source ?? document.field_sources?.[key] ?? null
      : document.field_sources?.[key] ?? machine.source ?? null
    const candidateValues = (machine.candidates ?? []).filter((candidate: ParsedCandidate) => !candidate.superseded)
      .map((candidate: ParsedCandidate) => candidate.raw_value?.trim() || textValue(candidate.value))
      .filter((candidate) => candidate && candidate !== '未识别')
    const raw = machine.raw_value?.trim()
    const candidates = [...new Set([...(raw ? [raw] : []), ...candidateValues])]
    return {
      key,
      document,
      label: savedFieldLabel(document, key) ?? (machine.label || key),
      // New parser receipts may provide a useful suggestion before human
      // confirmation. Show it as a suggestion and keep the row unresolved.
      status: mergedAudit.verification_status || mergedAudit.status || machine.verification_status || machine.status || 'needs_review',
      value: hasWorkingValue ? effectiveValue : effectiveValue ?? suggestedValue ?? machine.value,
      effectiveValue,
      hasWorkingValue,
      suggestedValue,
      source,
      sourceLabel: ({ code: '代码', ai: 'AI', human: '人工保存', unknown: '来源未知' } as Record<string, string>)[
        decision?.value_origin ?? machine.value_origin ?? ''] ?? sourceLabel(source),
      confidence: typeof decision?.confidence === 'number' ? decision.confidence : typeof source?.confidence === 'number'
        ? source.confidence
        : edited || decision?.value_origin === 'human' ? null
          : typeof machine.confidence === 'number' ? machine.confidence : null,
      machine,
      audit: mergedAudit,
      candidates,
      issues: [...new Set(machine.issues ?? [])],
    }
  })
}

export default function ParsingEvidencePanel({ documents, onLocate, locateOnSelect, onBrowseDocument, onSaveField, onConfirmField, onRelatedReview }: Props) {
  const canSave = !!onSaveField
  const canConfirm = !!onConfirmField
  const pending = useRef(false)
  const [pendingKey, setPendingKey] = useState<string | null>(null)
  const [commandError, setCommandError] = useState<{ key: string; message: string } | null>(null)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [openDocs, setOpenDocs] = useState<Record<string, boolean>>({})
  // 就地改过的值先放草稿里，点「确认」才落表；没有草稿就是原值。
  const [drafts, setDrafts] = useState<Record<string, unknown>>({})
  const documentRows = useMemo(() => documents.map((document) => {
    const rows = getRows(document)
    return { document, rows, pendingCount: rows.filter(needsReview).length, doneCount: rows.filter((row) => !needsReview(row)).length }
  }), [documents])
  const allRows = documentRows.flatMap(({ rows }) => rows)
  const unresolved = allRows.filter(needsReview).length
  const noLocator = allRows.filter((row) => !validLocator(row.source)).length
  const withCandidates = allRows.filter((row) => row.candidates.length > 0).length
  const filtering = !!query.trim() || filter !== 'all'
  const visibleDocuments = documentRows.map(({ document, rows, pendingCount, doneCount }) => ({ document, total: rows.length, pendingCount, doneCount,
    rows: rows.filter(row => {
      if (filter === 'review' && !needsReview(row)) return false
      if (filter === 'unlocated' && validLocator(row.source)) return false
      const term = query.trim().toLocaleLowerCase()
      return !term || [row.label, row.key, fieldValueText(row.key, row.value), document.doc_code, typeLabel(document.type_code)]
        .some(value => value.toLocaleLowerCase().includes(term))
    }),
  })).filter(({ rows }) => rows.length > 0)
    // 待核查多的材料浮在上面，全部核对完的材料沉到末尾（默认还会收成一行）。
    .sort((a, b) => b.pendingCount - a.pendingCount)
  const visibleCount = visibleDocuments.reduce((count, { rows }) => count + rows.length, 0)
  const resetFilters = () => { setQuery(''); setFilter('all') }

  const valueOf = (row: FieldRow) => {
    const key = draftKey(row)
    return canSave && key in drafts ? drafts[key] : row.value
  }
  const isDirty = (row: FieldRow) => {
    const key = draftKey(row)
    return canSave && key in drafts && JSON.stringify(drafts[key]) !== JSON.stringify(row.value)
  }
  const setDraft = (row: FieldRow, next: unknown) => {
    setDrafts(state => ({ ...state, [draftKey(row)]: next }))
  }
  /** 点「确认」：改过先保存并记录人工核实，没改只核实；成功后仅清除已提交草稿。 */
  const commit = async (row: FieldRow) => {
    if (pending.current) return
    const key = draftKey(row)
    pending.current = true
    setPendingKey(key); setCommandError(null)
    try {
      if (isDirty(row) && onSaveField) {
        const submittedValue = drafts[key]
        await onSaveField(row.document, row, submittedValue)
        // 保存没落定就把草稿留着，别让人以为已经存进去了。
        setDrafts(state => {
          // Keep edits made while the submitted value was being saved.
          if (JSON.stringify(state[key]) !== JSON.stringify(submittedValue)) return state
          const next = { ...state }
          delete next[key]
          return next
        })
      } else await onConfirmField?.(row.document, row)
    } catch {
      setCommandError({ key, message: '本次操作未确认，请核对提示后再操作；未保存的修改已保留。' })
    } finally {
      pending.current = false
      setPendingKey(null)
    }
  }
  if (!allRows.length) return <Empty description="该任务没有可展示的解析核验记录" />

  return <div className="field-evidence-panel">
    <div className="field-evidence-summary">
      <Typography.Text>{allRows.length} 个字段 · {unresolved} 项待核实 · {noLocator} 项无法定位</Typography.Text>
      <details><summary>核对状态说明</summary><p>待核实字段优先展示。AI已核对不代表人工确认或业务审核通过；原值、候选和修改记录可展开查看。
        {withCandidates ? `其中 ${withCandidates} 项有候选原文可对照。` : ''}</p></details>
    </div>
    <div className="field-evidence-toolbar" role="group" aria-label="字段筛选">
      <Input.Search aria-label="搜索字段" placeholder="搜索字段名、当前值或材料编号" allowClear
        value={query} onChange={event => setQuery(event.target.value)} />
      <Radio.Group aria-label="字段状态筛选" value={filter} onChange={event => setFilter(event.target.value)}
        optionType="button" size="small" options={[
          { value: 'all', label: `全部（${allRows.length}）` },
          { value: 'review', label: `待核实（${unresolved}）` },
          { value: 'unlocated', label: `无法定位（${noLocator}）` },
        ]} />
      <Typography.Text type="secondary" role="status">显示 {visibleCount} / {allRows.length} 个字段</Typography.Text>
      {filtering && <Button type="link" size="small" onClick={resetFilters}>清除字段筛选</Button>}
    </div>
    {!visibleDocuments.length && <Empty description="没有符合条件的字段">
      <Button onClick={resetFilters}>清除字段筛选</Button>
    </Empty>}
    {visibleDocuments.map(({ document, rows, total, pendingCount, doneCount }) => {
      const key = String(document.id)
      // 有待核查的默认展开；全部核对完的默认收成一行，这就是"确认完了"的样子。
      const open = openDocs[key] ?? (locateOnSelect || pendingCount > 0 || filtering)
      const pendingRows = rows.filter(needsReview).sort((a, b) => pendingRank(a) - pendingRank(b))
      const doneRows = rows.filter((row) => !needsReview(row))
      return (
        <section key={key} className="evidence-doc">
          <div className="evidence-doc-head" role="button" tabIndex={0} aria-expanded={open}
            onClick={() => setOpenDocs(state => ({ ...state, [key]: !open }))}
            onKeyDown={(event) => {
              if (event.target !== event.currentTarget) return
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                setOpenDocs(state => ({ ...state, [key]: !open }))
              }
            }}>
            <span className="evidence-doc-caret">{open ? '▾' : '▸'}</span>
            <Typography.Text strong>{typeLabel(document.type_code)}</Typography.Text>
            <Typography.Text type="secondary" className="evidence-doc-code">{document.doc_code}</Typography.Text>
            <Typography.Text type="secondary">{filtering ? `${rows.length} / ${total}` : total} 个字段</Typography.Text>
            {pendingCount > 0
              ? <Tag color="warning">{pendingCount} 项待核查</Tag>
              : <Tag color="success">全部 {doneCount} 项已核对</Tag>}
            {onBrowseDocument && document.pdf_file && (
              <Button type="link" size="small"
                onClick={(event) => {
                  // 阻止冒泡，避免点按钮同时折叠/展开这份材料
                  event.stopPropagation()
                  onBrowseDocument(document.doc_code)
                }}>浏览整份原件</Button>
            )}
          </div>
          {open && <div className="evidence-doc-body">
            {documentIssues(document).length > 0 && <Alert style={{ marginBottom: 10 }} type="warning"
              message={documentIssues(document).join('；')}
              description="相关字段和比较保持未核验；其他检查继续。可查看原件，修复解析后通过发起审核页重新解析并关联补件。" />}
            {isDebugMode() && <Collapse size="small" style={{ marginBottom: 10 }} items={[{ key: 'diagnostics', label: '解析诊断详情（调试）', children: <>
              <Typography.Text>材料编号：{document.doc_code}</Typography.Text>
              <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify({ errors: (document.fields?._parsing_current ?? document.fields?._parsing)?.document_errors ?? [],
                fields: rows.filter(row => row.issues.length).map(row => ({ field: row.key, codes: row.issues })) }, null, 2)}</pre>
            </> }]} />}
            {pendingRows.length > 0 && <div className="field-group">
              <div className="field-group-title">待核查 {pendingRows.length} 项（{canSave ? canConfirm ? '点开核对，改完点确认' : '点开核对，改完保存' : canConfirm ? '点开核对后确认' : '点开查看完整值与原件'}）</div>
              <div className="field-table-heading" aria-hidden="true"><span /><span>字段</span><span>当前值</span><span>核对状态</span><span>来源 / 识别置信度</span><span>详情</span></div>
              {pendingRows.map(row => <FieldRowItem key={row.key} row={row} value={valueOf(row)} dirty={isDirty(row)}
                canSave={canSave} canConfirm={canConfirm} saving={pendingKey === draftKey(row)} blocked={pendingKey !== null && pendingKey !== draftKey(row)} error={commandError?.key === draftKey(row) ? commandError.message : undefined} onDraft={next => setDraft(row, next)} onCommit={() => void commit(row)} onLocate={onLocate} locateOnSelect={locateOnSelect} onRelatedReview={onRelatedReview} documents={documents} />)}
            </div>}
            {doneRows.length > 0 && <div className="field-group">
              <div className="field-group-title">已核对 {doneRows.length} 项（点开可看完整值、原件位置{canSave ? '，也能直接改' : ''}）</div>
              <div className="field-table-heading" aria-hidden="true"><span /><span>字段</span><span>当前值</span><span>核对状态</span><span>来源 / 识别置信度</span><span>详情</span></div>
              {doneRows.map(row => <FieldRowItem key={row.key} row={row} value={valueOf(row)} dirty={isDirty(row)}
                canSave={canSave} canConfirm={canConfirm} saving={pendingKey === draftKey(row)} blocked={pendingKey !== null && pendingKey !== draftKey(row)} error={commandError?.key === draftKey(row) ? commandError.message : undefined} onDraft={next => setDraft(row, next)} onCommit={() => void commit(row)} onLocate={onLocate} locateOnSelect={locateOnSelect} onRelatedReview={onRelatedReview} documents={documents} />)}
            </div>}
          </div>}
        </section>
      )
    })}
  </div>
}


