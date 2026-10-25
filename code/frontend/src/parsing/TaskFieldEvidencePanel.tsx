import { useState } from 'react'
import { Button, Collapse, Empty, Space, Table, Tag, Tooltip, Typography } from 'antd'
import { EyeOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import type { DocumentOut, ParsedField } from '@/types'
import { fieldReview } from './fieldReview'
import { RowEvidenceTable } from './RowEvidenceTable'
import { CandidateText } from './CandidateText'

/**
 * 任务页的「字段证据」（只读）：让复核人在**已存在的任务**里也能看到字段级解析证据——
 * 保存值、机器候选与原文位置、待核实原因。创建任务第二步那套 `FieldEvidenceEditor` 是**可编辑**的，
 * 复核阶段不应让人改值，所以这里只读展示，编辑仍走规则结果里的字段更正入口。
 *
 * 展示收敛（与候选原文的收敛口径一致）：候选默认只给「最终采用值 + 与它不一致的候选」，
 * 其余折成「另有 N 条候选（展开）」；**收敛的只是显示**，解析回执与导出报告仍是全量。
 * 没有有效坐标时明确提示「无法定位」，不伪造高亮框。
 */
const MAX_INLINE_CANDIDATES = 3
const MAX_INLINE_REASONS = 2

const reasonLabels: Record<string, string> = {
  EVIDENCE_BBOX_MISSING: '缺少原文坐标，无法定位',
  INVALID_EVIDENCE_COORDINATES: '原文坐标无效，无法定位',
  LOW_OCR_SCORE: '文字识别分数偏低，需看原图',
  NO_VALUE: '未识别到字段值',
  CONFLICTING_VALUES: '识别到互相冲突的值',
  VALUE_SOURCE_MISMATCH: '识别值与原文位置不一致',
  EVIDENCE_MISSING_OR_UNKNOWN: '缺少可核验的原文证据',
  OCR_REQUEST_FAILED: 'OCR 请求失败，受影响字段未核验',
  IMAGE_REQUEST_DISABLED: '图像复核未执行',
  VISUAL_REVIEW_REQUIRED: '需要人工查看原件确认',
  PIXEL_VERIFICATION_REQUIRED: '需要查看原件图像核实',
  IDENTIFIER_SOURCE_INCOMPLETE: '编号原文依据不完整',
}

interface FieldAudit {
  machine?: ParsedField
  final_value?: unknown
  status?: string
  confirmation_reason?: string | null
}

interface EvidenceRow {
  key: string
  document: DocumentOut
  machine: ParsedField
  label: string
  finalValue: unknown
  reasons: string[]
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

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

function candidateTexts(machine: ParsedField): string[] {
  const out: string[] = []
  for (const candidate of machine.candidates ?? []) {
    if (!isRecord(candidate)) continue
    const raw = typeof candidate.raw_value === 'string' ? candidate.raw_value.trim() : ''
    const text = raw || (candidate.value == null ? '' : String(candidate.value).trim())
    if (text) out.push(text)
  }
  return [...new Set(out)]
}

function validLocator(machine: ParsedField): boolean {
  const source = machine.source
  const bbox = source?.bbox
  return Number.isInteger(source?.page) && (source?.page ?? 0) > 0
    && Array.isArray(bbox) && bbox.length === 4 && bbox.every((value) => Number.isFinite(value))
    && bbox.every((value) => value >= 0 && value <= 1)
    && bbox[2] > bbox[0] && bbox[3] > bbox[1]
}

/** 候选折叠：采用值放最前（若它也出现在候选里），其余按原序；默认最多 3 条。 */
function CandidateCell({ candidates, adopted }: { candidates: string[]; adopted: string }) {
  const [expanded, setExpanded] = useState(false)
  const norm = (value: string) => value.replace(/\s+/g, '').toLowerCase()
  if (!candidates.length) return <Typography.Text type="secondary">暂无候选原文</Typography.Text>
  const ordered = (() => {
    if (!adopted) return candidates
    const same = candidates.filter((candidate) => norm(candidate) === norm(adopted))
    const differs = candidates.filter((candidate) => norm(candidate) !== norm(adopted))
    return same.length ? [same[0], ...differs] : differs
  })()
  const shown = expanded ? ordered : ordered.slice(0, MAX_INLINE_CANDIDATES)
  const hidden = ordered.length - shown.length
  return (
    <Space direction="vertical" size={2}>
      {shown.map((candidate, index) => (
        <span key={index}><CandidateText text={candidate} /></span>
      ))}
      {hidden > 0 && !expanded && (
        <Typography.Link onClick={() => setExpanded(true)}>另有 {hidden} 条候选（展开）</Typography.Link>
      )}
      {expanded && <Typography.Link onClick={() => setExpanded(false)}>收起其余候选</Typography.Link>}
    </Space>
  )
}

function ReasonCell({ reasons }: { reasons: string[] }) {
  const [expanded, setExpanded] = useState(false)
  if (!reasons.length) return <Typography.Text type="secondary">未提供原因码</Typography.Text>
  const shown = expanded ? reasons : reasons.slice(0, MAX_INLINE_REASONS)
  const hidden = reasons.length - shown.length
  return (
    <Space wrap size={[4, 4]}>
      {shown.map((reason) => (
        <Tooltip key={reason} title={reason}><Tag>{reasonLabels[reason] ?? reason}</Tag></Tooltip>
      ))}
      {hidden > 0 && !expanded && (
        <Typography.Link onClick={() => setExpanded(true)}>另有 {hidden} 条原因</Typography.Link>
      )}
    </Space>
  )
}

interface Props {
  documents: DocumentOut[]
  onLocateField: (docId: number, fieldKey: string) => void
  onBrowseDocument: (docId: number) => void
  onLocateSource?: (source: NonNullable<ParsedField['source']>) => void
}

export default function TaskFieldEvidencePanel({ documents, onLocateField, onBrowseDocument, onLocateSource }: Props) {
  const groups = documents.map((document) => {
    const audits = isRecord(document.fields?._parsing?.fields)
      ? (document.fields._parsing.fields as Record<string, FieldAudit>)
      : {}
    const rows: EvidenceRow[] = Object.entries(audits).map(([key, audit]) => {
      const machine = audit.machine ?? ({ key, label: key, value: null, kind: 'text', confidence: 0 } as ParsedField)
      return {
        key,
        document,
        machine,
        label: machine.label || key,
        finalValue: audit.final_value,
        reasons: [...new Set(machine.issues ?? [])],
      }
    })
    const pending = rows.filter((row) => !['accepted', 'confirmed'].includes(row.machine.status ?? '')).length
    return { document, rows, pending }
  })

  const total = groups.reduce((sum, group) => sum + group.rows.length, 0)
  if (!total) return <Empty description="该任务没有可展示的字段级解析证据" />

  const columns: ColumnsType<EvidenceRow> = [
    {
      title: '字段 / 状态',
      width: 200,
      render: (_, row) => {
        const review = fieldReview(row.machine, row.machine)
        return (
          <Space direction="vertical" size={2}>
            <Typography.Text strong>{row.label}</Typography.Text>
            <Tag color={review.color}>{review.label}</Tag>
          </Space>
        )
      },
    },
    {
      title: '保存值',
      width: 170,
      render: (_, row) => row.finalValue == null || row.finalValue === ''
        ? <Typography.Text type="secondary">未识别</Typography.Text>
        : textValue(row.finalValue),
    },
    {
      title: '机器候选（默认折叠）',
      width: 300,
      render: (_, row) => (
        <CandidateCell
          candidates={candidateTexts(row.machine)}
          adopted={row.finalValue == null ? '' : textValue(row.finalValue).trim()}
        />
      ),
    },
    {
      title: '待核实原因',
      width: 260,
      render: (_, row) => <ReasonCell reasons={row.reasons} />,
    },
    {
      title: '原文位置',
      width: 180,
      render: (_, row) => {
        const page = row.machine.source?.page
        if (validLocator(row.machine)) {
          return (
            <Button type="link" size="small" icon={<EyeOutlined />}
              onClick={() => onLocateField(row.document.id, row.key)}>
              定位原文 · 第 {page} 页
            </Button>
          )
        }
        if (row.document.pdf_file) {
          return (
            <Space direction="vertical" size={0}>
              <Tag color="warning">无法定位</Tag>
              <Button type="link" size="small" onClick={() => onBrowseDocument(row.document.id)}>
                {page ? `查看第 ${page} 页原件（无坐标）` : '查看原件（未定位）'}
              </Button>
            </Space>
          )
        }
        return <Tag color="warning">无法定位：无原件</Tag>
      },
    },
  ]

  return (
    <Collapse
      defaultActiveKey={groups[0]?.document.id ? [String(groups[0].document.id)] : []}
      items={groups.filter((group) => group.rows.length > 0).map(({ document, rows, pending }) => ({
        key: String(document.id),
        label: (
          <Space wrap>
            <Tag>{document.doc_code}</Tag>
            <Typography.Text strong>{document.type_code}</Typography.Text>
            <Typography.Text type="secondary">{rows.length} 个字段</Typography.Text>
            <Typography.Text type={pending ? 'warning' : 'secondary'}>{pending} 项待核实</Typography.Text>
            {document.pdf_file && (
              <Button type="link" size="small"
                onClick={(event) => { event.stopPropagation(); onBrowseDocument(document.id) }}>
                浏览整份原件
              </Button>
            )}
          </Space>
        ),
        children: (
          <Table<EvidenceRow>
            rowKey="key"
            size="small"
            columns={columns}
            dataSource={rows}
            pagination={rows.length > 12 ? { pageSize: 12, size: 'small', showSizeChanger: false } : false}
            scroll={{ x: 1110 }}
            expandable={{
              rowExpandable: (row) => !!row.machine.row_results?.length,
              expandedRowRender: (row) => (
                <RowEvidenceTable field={row.machine} onLocate={onLocateSource} />
              ),
            }}
          />
        ),
      }))}
    />
  )
}