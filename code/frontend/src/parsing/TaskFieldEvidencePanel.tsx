import { useState } from 'react'
import {
  App,
  Button,
  Collapse,
  Empty,
  Input,
  Modal,
  Radio,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import { EyeOutlined } from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { api } from '@/api'
import type {
  DocumentOut,
  FieldVerificationInput,
  FieldVerificationStatus,
  ParsedField,
  TaskDetail,
} from '@/types'
import { fieldReview } from './fieldReview'
import { fieldValueText } from './fieldRowsText'
import { ValueText } from './ValueText'
import { RowEvidenceTable } from './RowEvidenceTable'
import { CandidateText } from './CandidateText'

/**
 * 任务页的「字段证据」（只读 + 人工核实入口）：
 * - 让复核人在**已存在的任务**里看到字段级解析证据：保存值、机器候选、待核实原因、原文位置；
 * - 冲突候选**不得当成已确认的值**：这里只展示候选，**选定必须是一次显式操作**，
 *   选定后写回"人工核实层"并留痕（谁、何时、依据），机器回执 `_parsing` 不动；
 * - 「原件确实没有 / 原件被遮挡」也要能登记——那是**终态**：只解除"阻断比对"，
 *   **不得作为通过依据**（后端按此判定），因此界面文案不说"通过"，只说"已登记核实"。
 *
 * 展示收敛：候选默认只给「最终采用值 + 与它不一致的候选」，最多 3 条，其余折成
 * 「另有 N 条候选（展开）」；超长候选只显示首行（「展开全文」可看全）。**收敛的只是显示**，
 * 解析回执、审计与导出报告仍是全量。没有有效坐标时明确提示「无法定位」，不伪造高亮框。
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

const verificationLabels: Record<FieldVerificationStatus, string> = {
  confirmed: '已核实选定值',
  absent_in_source: '原件确实没有',
  masked_in_source: '原件被遮挡',
}

const verificationColors: Record<FieldVerificationStatus, string> = {
  confirmed: 'success',
  absent_in_source: 'warning',
  masked_in_source: 'warning',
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
  verification?: FieldVerificationInput
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/** 人工填写框要能回写原字段，行字段仍按 JSON 预填（那是机器契约，不是给人读的）。 */
function editableValue(value: unknown): string {
  if (value == null) return ''
  if (typeof value === 'object') return JSON.stringify(value, null, 2)
  return String(value)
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
  code: string
  documents: DocumentOut[]
  canVerify: boolean
  onLocateField: (docId: number, fieldKey: string) => void
  onBrowseDocument: (docId: number) => void
  onLocateSource?: (source: NonNullable<ParsedField['source']>) => void
  onDetailUpdated: (detail: TaskDetail) => void
}

export default function TaskFieldEvidencePanel({
  code,
  documents,
  canVerify,
  onLocateField,
  onBrowseDocument,
  onLocateSource,
  onDetailUpdated,
}: Props) {
  const { message } = App.useApp()
  const [target, setTarget] = useState<EvidenceRow | null>(null)
  const [mode, setMode] = useState<FieldVerificationStatus>('confirmed')
  const [chosen, setChosen] = useState('')
  const [basis, setBasis] = useState('')
  const [sourceRef, setSourceRef] = useState('')
  const [saving, setSaving] = useState(false)

  const groups = documents.map((document) => {
    const latest = new Map<string, FieldVerificationInput>()
    for (const item of document.field_verifications ?? []) latest.set(item.field_key, item)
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
        verification: latest.get(key),
      }
    })
    const pending = rows.filter((row) => !row.verification
      && !['accepted', 'confirmed'].includes(row.machine.status ?? '')).length
    return { document, rows, pending }
  })

  const total = groups.reduce((sum, group) => sum + group.rows.length, 0)
  if (!total) return <Empty description="该任务没有可展示的字段级解析证据" />

  const openVerify = (row: EvidenceRow) => {
    setTarget(row)
    setMode('confirmed')
    setChosen(editableValue(row.finalValue))
    setBasis('')
    setSourceRef('')
  }

  const submit = async () => {
    if (!target) return
    const needsRef = mode === 'absent_in_source' || mode === 'masked_in_source'
    if (needsRef && !sourceRef.trim()) {
      message.warning('登记"原件确实没有 / 原件被遮挡"必须填写出处')
      return
    }
    if (mode === 'confirmed' && !chosen.trim()) {
      message.warning('请先从候选里选定一个值（或在输入框填写实际值）再保存')
      return
    }
    setSaving(true)
    try {
      const docId = target.document.id
      // 选定值先写入字段（后端会自动重跑核对），再登记人工核实终态留痕
      if (mode === 'confirmed') {
        await api.updateDocFields(code, docId, [{ field_key: target.key, value: chosen.trim() }])
      }
      const detail = await api.verifyDocumentFields(code, docId, [{
        field_key: target.key,
        status: mode,
        basis_note: basis.trim(),
        source_ref: sourceRef.trim(),
      }])
      onDetailUpdated(detail)
      setTarget(null)
      message.success(
        mode === 'confirmed' ? '已选定并登记核实；核对结果已重跑'
          : '已登记"原件没有/被遮挡"；该字段不再阻断比对，但不作为通过依据',
      )
    } catch {
      // 拦截器已提示
    } finally {
      setSaving(false)
    }
  }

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
        : <ValueText text={fieldValueText(row.key, row.finalValue)} />,
    },
    {
      title: '机器候选（默认折叠）',
      width: 280,
      render: (_, row) => (
        <CandidateCell
          candidates={candidateTexts(row.machine)}
          adopted={row.finalValue == null ? '' : fieldValueText(row.key, row.finalValue).trim()}
        />
      ),
    },
    {
      title: '待核实原因',
      width: 240,
      render: (_, row) => <ReasonCell reasons={row.reasons} />,
    },
    {
      title: '原文位置',
      width: 170,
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
    {
      title: '人工核实',
      width: 210,
      render: (_, row) => {
        if (row.verification) {
          return (
            <Space direction="vertical" size={2}>
              <Tag color={verificationColors[row.verification.status]}>
                {verificationLabels[row.verification.status]}
              </Tag>
              {row.verification.basis_note
                ? <Typography.Text type="secondary">{row.verification.basis_note}</Typography.Text>
                : <Typography.Text type="secondary">（未填写理由，仅记录处置人）</Typography.Text>}
            </Space>
          )
        }
        if (!canVerify) return <Typography.Text type="secondary">待审核人核实</Typography.Text>
        return (
          <Button size="small" onClick={() => openVerify(row)}>
            {candidateTexts(row.machine).length ? '从候选里选定 / 登记核实' : '登记核实'}
          </Button>
        )
      },
    },
  ]

  const candidates = target ? candidateTexts(target.machine) : []

  return <>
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
            /* 字段不多，一页铺开往下滚就好：翻页会把同一份材料的字段切开，核对时容易漏。 */
            pagination={false}
            scroll={{ x: 1260 }}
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
    <Modal
      title={target ? `人工核实：${target.label}` : '人工核实'}
      open={!!target}
      onCancel={() => setTarget(null)}
      onOk={() => void submit()}
      confirmLoading={saving}
      okText="保存核实并重跑核对"
      cancelText="取消"
      destroyOnHidden
      width={560}
    >
      <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
        候选值本身不是已确认值：请对照原件显式选定。选定与登记都会留痕（谁、何时、依据），
        机器识别回执不会被改动。登记「原件没有 / 被遮挡」只解除阻断比对，不作为通过依据。
      </Typography.Paragraph>
      <Radio.Group value={mode} onChange={(event) => setMode(event.target.value)}
        style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <Radio value="confirmed">从候选里选定实际值（或手工填写）</Radio>
        <Radio value="absent_in_source">原件确实没有这个字段</Radio>
        <Radio value="masked_in_source">原件被遮挡 / 看不清</Radio>
      </Radio.Group>
      {mode === 'confirmed' && <>
        {candidates.length > 0 && <Radio.Group value={chosen} onChange={(event) => setChosen(event.target.value)}
          style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 12 }}>
          {candidates.slice(0, 12).map((candidate) => (
            <Radio key={candidate} value={candidate}>
              <CandidateText text={candidate} />
            </Radio>
          ))}
        </Radio.Group>}
        <Input style={{ marginTop: 10 }} value={chosen} placeholder="选定值（可从上方候选选，也可手工填写）"
          onChange={(event) => setChosen(event.target.value)} />
      </>}
      <Input.TextArea style={{ marginTop: 10 }} rows={2} value={basis} maxLength={500}
        placeholder="核实依据（可空：不填也会记录处置人，并在复核时标出「未填写理由」）"
        onChange={(event) => setBasis(event.target.value)} />
      {(mode === 'absent_in_source' || mode === 'masked_in_source') && (
        <Input style={{ marginTop: 10 }} value={sourceRef} maxLength={200}
          placeholder="出处（必填）：如 字段识别（授信部分）.xlsx sheet1!A2:A16 / 组织方补足来源"
          onChange={(event) => setSourceRef(event.target.value)} />
      )}
      {target?.reasons.length ? <Typography.Paragraph type="secondary" style={{ marginTop: 10, marginBottom: 0 }}>
        当前待核实原因：{target.reasons.map((reason) => reasonLabels[reason] ?? reason).join('；')}
      </Typography.Paragraph> : null}
    </Modal>
  </>
}