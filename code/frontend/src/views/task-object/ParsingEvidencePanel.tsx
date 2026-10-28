import { useMemo, useState } from 'react'
import { typeLabel } from '@/utils'
import { Alert, Button, Collapse, Empty, Input, Radio, Space, Table, Tag, Tooltip, Typography } from 'antd'
import { EditOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { DocumentOut, FieldSource, ParsedCandidate, ParsedField } from '@/types'
import { CandidateText } from '@/parsing/CandidateText'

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
  onBrowseDocument?: (docCode: string) => void
  onEditField?: (document: DocumentOut, row: FieldRow) => void
  onConfirmField?: (document: DocumentOut, row: FieldRow) => void
}

const issueLabels: Record<string, string> = {
  OCR_REQUEST_FAILED: '本次文字识别请求失败，这份材料需要重试',
  SEMANTIC_REQUEST_FAILED: '文字已识别，但业务字段整理请求失败，需要重试字段提取',
  VISION_IMAGE_NOT_AUTHORIZED: '尚未启用原件图像核实，相关字段保留待核实',
  LOW_OCR_SCORE: 'OCR 识别置信度低，需核对原件',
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
  conflict: '候选冲突',
  missing: '未识别',
  needs_review: '待核实',
}

function textValue(value: unknown): string {
  if (value == null || value === '') return '未识别'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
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

/**
 * 候选原文默认收敛（防止把解析器内部材料整摊在表格里）：
 *   默认只给「最终采用值 + 与它不一致的候选」，其余折成「另有 N 条候选（展开）」——
 *   与采用值一致的候选没有信息量，而"不一致"的候选才是要人看一眼"是不是选错了"的。
 *   这里收敛的只是**显示**：解析回执、审计与导出报告里仍是全量候选，候选没有被丢弃。
 *   采用值本身在左侧「保存值」列已显示，故不在这里另造一条；若采用值也出现在候选里，则把它排在最前。
 */
const MAX_INLINE_CANDIDATES = 1

function CandidateCell({ row }: { row: FieldRow }) {
  const [expanded, setExpanded] = useState(false)
  const norm = (value: string) => value.replace(/\s+/g, '').toLowerCase()
  const adopted = row.value == null || row.value === '' ? '' : textValue(row.value).trim()
  const ordered = (() => {
    if (!row.candidates.length) return []
    if (!adopted) return row.candidates
    const same = row.candidates.filter((candidate) => norm(candidate) === norm(adopted))
    const differs = row.candidates.filter((candidate) => norm(candidate) !== norm(adopted))
    return same.length ? [same[0], ...differs] : differs
  })()
  if (!ordered.length) return <Typography.Text type="secondary">暂无候选原文</Typography.Text>
  const shown = expanded ? ordered : ordered.slice(0, MAX_INLINE_CANDIDATES)
  const hidden = ordered.length - shown.length
  return (
    <Space direction="vertical" size={2}>
      {shown.map((candidate, index) => (
        <CandidateText key={`${row.key}-${index}`} text={candidate} />
      ))}
      {hidden > 0 && (
        <Typography.Link onClick={() => setExpanded(true)}>另有 {hidden} 条候选（展开）</Typography.Link>
      )}
      {expanded && hidden === 0 && ordered.length > MAX_INLINE_CANDIDATES && (
        <Typography.Link onClick={() => setExpanded(false)}>收起其余候选</Typography.Link>
      )}
    </Space>
  )
}

function getRows(document: DocumentOut): FieldRow[] {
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
    const hasWorkingValue = decision != null && Object.prototype.hasOwnProperty.call(decision, 'value')
    const effectiveValue = hasWorkingValue ? decision.value
      : mergedAudit.final_value ?? mergedAudit.effective_value ?? machine.effective_value
    const suggestedValue = mergedAudit.suggested_value ?? machine.suggested_value
    const edited = Array.isArray(document.fields?._field_edits)
      && document.fields._field_edits.some((edit: { field_key?: string }) => edit.field_key === key)
    const source: FieldSource | null = decision
      ? decision.source ?? document.field_sources?.[key] ?? null
      : document.field_sources?.[key] ?? (edited ? null : machine.source) ?? null
    const candidateValues = (machine.candidates ?? []).map((candidate: ParsedCandidate) =>
      candidate.raw_value?.trim() || textValue(candidate.value),
    ).filter((candidate) => candidate && candidate !== '未识别')
    const raw = machine.raw_value?.trim()
    const candidates = [...new Set([...(raw ? [raw] : []), ...candidateValues])]
    return {
      key,
      document,
      label: machine.label || key,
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
        : typeof machine.confidence === 'number' ? machine.confidence : null,
      machine,
      audit: mergedAudit,
      candidates,
      issues: [...new Set(machine.issues ?? [])],
    }
  })
}

export default function ParsingEvidencePanel({ documents, onLocate, onBrowseDocument, onEditField, onConfirmField }: Props) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [expandedDocuments, setExpandedDocuments] = useState<string[] | null>(null)
  const [filteredExpansion, setFilteredExpansion] = useState<{ signature: string; keys: string[] } | null>(null)
  const documentRows = useMemo(() => documents.map((document) => ({ document, rows: getRows(document) })), [documents])
  const allRows = documentRows.flatMap(({ rows }) => rows)
  const needsReview = (row: FieldRow) => !['accepted', 'confirmed', 'verified'].includes(row.status)
  const unresolved = allRows.filter(needsReview).length
  const noLocator = allRows.filter((row) => !validLocator(row.source)).length
  const withCandidates = allRows.filter((row) => row.candidates.length > 0).length
  const filtering = !!query.trim() || filter !== 'all'
  const filterSignature = JSON.stringify([query, filter])
  const visibleDocuments = documentRows.map(({ document, rows }) => ({ document, total: rows.length,
    rows: rows.filter(row => {
      if (filter === 'review' && !needsReview(row)) return false
      if (filter === 'unlocated' && validLocator(row.source)) return false
      const term = query.trim().toLocaleLowerCase()
      return !term || [row.label, row.key, textValue(row.value), document.doc_code, typeLabel(document.type_code)]
        .some(value => value.toLocaleLowerCase().includes(term))
    }),
  })).filter(({ rows }) => rows.length > 0)
  const visibleCount = visibleDocuments.reduce((count, { rows }) => count + rows.length, 0)
  const resetFilters = () => { setQuery(''); setFilter('all') }

  const columns: ColumnsType<FieldRow> = [
    {
      title: '字段 / 状态',
      width: 180,
      render: (_, row) => {
        const autoAdopted = row.status === 'accepted' && row.machine.adoption_basis === 'auto_basic_field'
        return <Space direction="vertical" size={2}>
        <Typography.Text strong>{row.label}</Typography.Text>
        <Tooltip title={autoAdopted
          ? '该字段的值由规则自动采信（原文可核、格式可过、无互相矛盾），未经人工确认；可以直接修改，改动会留痕。真出错由后续规则和跨单据比对发现。'
          : row.status === 'verified'
            ? '这是系统对字段的核对结果，不代表人工确认、业务规则通过或最终批准。'
            : undefined}>
          <Tag color={['accepted', 'confirmed', 'verified'].includes(row.status) ? 'success' : 'warning'}>
            {autoAdopted ? '自动采信（可改）'
              : row.status === 'verified' && row.sourceLabel === 'AI' ? 'AI已核对' : statusLabels[row.status] ?? row.status}
          </Tag>
        </Tooltip>
        <Tag>
          {row.hasWorkingValue || row.effectiveValue != null ? '工作值' : row.suggestedValue != null ? '建议值' : '无值'}
        </Tag>
        <Tooltip title={row.sourceLabel === 'AI' && row.confidence != null
          ? '模型自报置信度，不是经过统计验证的准确率，也不代表人工确认。'
          : row.sourceLabel === '人工保存' ? '存在登录账号保存记录（可能为同值保存）；这项来源记录不代表已执行人工核实。是否确认请以字段状态为准。' : undefined}>
          <Typography.Text type="secondary">{row.sourceLabel}{row.confidence != null
            ? ` · ${row.sourceLabel === 'AI' ? '自报置信度' : '置信度'} ${(row.confidence * 100).toFixed(0)}%` : ''}</Typography.Text>
        </Tooltip>
      </Space>
      },
    },
    {
      title: '当前值（可修改）',
      dataIndex: 'value',
      width: 260,
      render: (value, row) => <Space direction="vertical" size={2} style={{ width: '100%' }}>
        {value == null || value === ''
          ? <Typography.Text type="secondary">未识别到</Typography.Text>
          : <Typography.Text strong style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
              {textValue(value)}
            </Typography.Text>}
        {row.effectiveValue != null && row.suggestedValue != null && textValue(row.effectiveValue) !== textValue(row.suggestedValue) && (
          <Typography.Text type="warning" style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            建议：{textValue(row.suggestedValue)}
          </Typography.Text>
        )}
        {!row.hasWorkingValue && row.effectiveValue == null && row.suggestedValue != null && <Tag color="warning">待核实建议</Tag>}
      </Space>,
    },
    {
      title: '候选原文',
      width: 260,
      render: (_, row) => <CandidateCell row={row} />,
    },
    {
      title: '判定原因 / 提醒',
      width: 280,
      render: (_, row) => <Space direction="vertical" size={6} style={{ width: '100%' }}>
        {row.audit.reason && <Typography.Text>{row.audit.reason}</Typography.Text>}
        {row.audit.reminder && <Typography.Text type="warning">提醒：{Array.isArray(row.audit.reminder) ? row.audit.reminder.join('；') : row.audit.reminder}</Typography.Text>}
        {!!row.audit.evidence_refs?.length && <Collapse size="small" items={[{
          key: 'refs', label: '字段证据引用',
          children: <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify(row.audit.evidence_refs, null, 2)}</pre>,
        }]} />}
        {row.issues.length
          ? row.issues.map((issue) => <Tooltip key={issue} title={issueLabels[issue] ?? '解析器返回的原因码'}>
              <Tag>{issueLabels[issue] ?? '此项尚未完成核实'}</Tag>
            </Tooltip>)
          : row.audit.confirmation_reason
            ? <Typography.Text>{row.audit.confirmation_reason}</Typography.Text>
            : !row.audit.reason && !row.audit.reminder
              ? <Typography.Text type="secondary">未提供补充说明</Typography.Text> : null}
      </Space>,
    },
    {
      title: '原文位置',
      width: 170,
      render: (_, row) => {
        const decision = row.document.field_decisions?.[row.key]
        const edited = Array.isArray(row.document.fields?._field_edits)
          && row.document.fields._field_edits.some((edit: { field_key?: string }) => edit.field_key === row.key)
        const source = decision
          ? (decision.source ?? row.document.field_sources?.[row.key] ?? null)
          : (row.document.field_sources?.[row.key] ?? (edited ? null : row.machine.source))
        if (validLocator(source)) {
          return <Button type="link" size="small" onClick={() => onLocate({
            doc_code: row.document.doc_code,
            type_code: row.document.type_code,
            field_key: row.key,
            pdf_file: row.document.pdf_file,
            page: source.page,
            bbox: source.bbox,
          })}>{`定位原文 · 第 ${source.page} 页`}</Button>
        }
        if (row.document.pdf_file) {
          return <Space direction="vertical" size={0}>
            <Tag color="warning">无法定位</Tag>
            <Button type="link" size="small" onClick={() => onLocate({
              doc_code: row.document.doc_code,
              type_code: row.document.type_code,
              field_key: row.key,
              pdf_file: row.document.pdf_file,
            })}>查看原件</Button>
          </Space>
        }
        return <Tag color="warning">无法定位：无原件</Tag>
      },
    },
    {
      title: '操作',
      width: 150,
      render: (_, row) => <Space size={4} wrap>
        {onEditField && <Button size="small" icon={<EditOutlined />} onClick={() => onEditField(row.document, row)}>修改</Button>}
        {onConfirmField && !['accepted', 'confirmed', 'verified'].includes(row.status) && <Button size="small" type="link" onClick={() => onConfirmField(row.document, row)}>确认</Button>}
      </Space>,
    },
  ]

  if (!allRows.length) return <Empty description="该任务没有可展示的解析核验记录" />

  return <div className="field-evidence-panel">
    <Alert
      type={unresolved || noLocator ? 'warning' : 'success'}
      showIcon
      style={{ marginBottom: 14 }}
      message={`${allRows.length} 个字段，${unresolved} 项待核实，${withCandidates} 项有候选原文，${noLocator} 项无法定位`}
      description="这里展示字段工作值及核对状态。AI已核对是模型对字段的判断；人工确认以人工核实记录为准，字段核对不代表业务规则通过。空值、候选冲突和缺少有效页码/坐标都不会自动判为通过。"
    />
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
    <Collapse
      activeKey={filtering ? filteredExpansion?.signature === filterSignature ? filteredExpansion.keys
        : visibleDocuments.map(({ document }) => String(document.id))
        : expandedDocuments ?? (visibleDocuments[0] ? [String(visibleDocuments[0].document.id)] : [])}
      onChange={keys => {
        const next = Array.isArray(keys) ? keys : [keys]
        if (filtering) setFilteredExpansion({ signature: filterSignature, keys: next })
        else setExpandedDocuments(next)
      }}
      items={visibleDocuments.map(({ document, rows, total }) => ({
        key: String(document.id),
        label: <Space wrap>
          <Typography.Text strong>{typeLabel(document.type_code)}</Typography.Text>
          <Typography.Text type="secondary">{filtering ? `${rows.length} / ${total}` : total} 个字段</Typography.Text>
          <Typography.Text type="secondary">
            {rows.filter((row) => !['accepted', 'confirmed', 'verified'].includes(row.status)).length} 项待核实
          </Typography.Text>
          {onBrowseDocument && document.pdf_file && (
            <Button type="link" size="small"
              onClick={(event) => {
                // 阻止冒泡，避免点击按钮同时折叠/展开该面板
                event.stopPropagation()
                onBrowseDocument(document.doc_code)
              }}>浏览整份原件</Button>
          )}
        </Space>,
        children: <>
          {documentIssues(document).length > 0 && <Alert style={{ marginBottom: 10 }} type="warning"
            message={documentIssues(document).join('；')}
            description="相关字段和比较保持未核验；其他检查继续。可查看原件，修复解析后通过发起审核页重新解析并关联补件。" />}
          <Collapse size="small" style={{ marginBottom: 10 }} items={[{ key: 'diagnostics', label: '解析诊断详情', children: <>
            <Typography.Text>材料编号：{document.doc_code}</Typography.Text>
            <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify({ errors: (document.fields?._parsing_current ?? document.fields?._parsing)?.document_errors ?? [],
              fields: rows.filter(row => row.issues.length).map(row => ({ field: row.key, codes: row.issues })) }, null, 2)}</pre>
          </> }]} />
          <Table<FieldRow>
          key={`${filter}-${query}`}
          className="field-evidence-table"
          rowKey="key"
          size="small"
          tableLayout="fixed"
          columns={columns}
          dataSource={rows}
          pagination={rows.length > 12 ? { pageSize: 12, size: 'small', showSizeChanger: false } : false}
          scroll={{ x: 1280 }}
          />
        </>,
      }))}
    />
  </div>
}


