import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import {
  App as AntdApp,
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Col,
  Collapse,
  Empty,
  Form,
  Input,
  Modal,
  Result,
  Row,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Tooltip,
} from 'antd'
import {
  ArrowLeftOutlined,
  CheckOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  FileDoneOutlined,
  MailOutlined,
  PaperClipOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SendOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useAuthStore } from '@/stores/auth'
import { api } from '@/api'
import { checkText, checkType, DIMENSION_NAME, fieldLabel, fmt, statusText, statusType, typeLabel } from '@/utils'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { ReviewEvent, CheckResult, DocumentOut, FieldSource, RuleResultOperand } from '@/types'
import { useChecks, type RowData } from './task-object/hooks/useChecks'
import { useAiSession } from './task-object/hooks/useAiSession'
import { usePdfLocator } from './task-object/hooks/usePdfLocator'
import { useSupplement } from './task-object/hooks/useSupplement'
import { useObjectGraph } from './task-object/hooks/useObjectGraph'
import ObjectGraph from './task-object/ObjectGraph'

// 需处理项（智能审核事件）类型 / 严重度中文名
const EVENT_TYPE_NAME: Record<string, string> = {
  risk: '风险事件',
  manual: '人工处理事件',
  failure: '执行失败事件',
}
const SEVERITY_NAME: Record<string, string> = {
  high: '高',
  medium: '中',
  low: '低',
}

const statColor: Record<string, string> = {
  pass: 'var(--green)',
  fail: 'var(--red)',
  warn: 'var(--amber)',
}

// 单据字段值 → 可编辑/可显示的文本（数组用、拼接，空值显示占位）
function fmtFieldValue(raw: unknown): string {
  if (raw == null || raw === '') return ''
  if (Array.isArray(raw)) return raw.join('、')
  if (typeof raw === 'object') return JSON.stringify(raw)
  return String(raw)
}

export default function TaskObjectView() {
  const { code = '' } = useParams<{ code: string }>()
  const navigate = useNavigate()
  const { message } = AntdApp.useApp()
  const role = useAuthStore((s) => s.role)
  const displayName = useAuthStore((s) => s.displayName)
  const canReview = role === 'reviewer'

  const checks = useChecks(code, displayName, message)
  const {
    detail,
    setDetail,
    results,
    loading,
    acting,
    summaryGenerating,
    comment,
    setComment,
    mail,
    setMail,
    summaryFeedback,
    setSummaryFeedback,
    includeAttachments,
    setIncludeAttachments,
    counts,
    attachableDocs,
    downloadDoc,
    genMail,
    applySummaryToMail,
    regenerateMail,
    copyMail,
    load,
    refreshResults,
    patchFieldValue,
    doReturn,
    doComplete,
  } = checks

  const aiAlreadyStarted = !!detail && ['ai_reviewing', 'to_recheck', 'need_supplement', 'completed'].includes(detail.status)

  const ai = useAiSession(
    code,
    async () => {
      await refreshResults()
    },
    (status) => setDetail((prev) => (prev ? { ...prev, status } : prev)),
    applySummaryToMail,
    aiAlreadyStarted,
  )

  const pdf = usePdfLocator(detail, message)
  const supp = useSupplement(code, (d) => setDetail(d), message)

  // 对象链路图 + 支付指令↔支持性材料匹配 + 节点状态灯
  const graph = useObjectGraph(detail, results)

  const canSupplement = !canReview && detail?.status === 'need_supplement'
  const [leftAuditCollapsed, setLeftAuditCollapsed] = useState(false)
  const [rightAuditCollapsed, setRightAuditCollapsed] = useState(false)

  // 初始加载：详情 + 结果
  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code])

  // 结果/详情/意见/附件选项变化时重新生成邮件草稿（对应 Vue 的 watch(results, genMail)）
  useEffect(() => {
    genMail()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [results, detail, comment, includeAttachments])

  const aiStatusTag = useMemo(() => {
    if (ai.aiRunning) return { color: 'processing', label: '分析中' }
    if (ai.started) return { color: 'success', label: '分析完成' }
    return { color: 'default', label: '待启动' }
  }, [ai.aiRunning, ai.started])

  // ======= Tab 1：规则审核结果 =======
  // 字段编辑（经办人/审核人皆可更正抓取内容）
  const [editRow, setEditRow] = useState<{
    docId: number
    fieldKey: string
    label: string
  } | null>(null)
  const [editValue, setEditValue] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)

  const openEdit = (row: RowData) => {
    const s = row.source
    if (!s?.doc_id || !s?.field_key) {
      message.info('该行无法定位到具体单据字段，暂不支持编辑')
      return
    }
    setEditRow({ docId: s.doc_id, fieldKey: s.field_key, label: row.label })
    setEditValue(row.value)
  }

  // 「单据字段复核」内联编辑：按文件逐项改字段值
  const [docEdit, setDocEdit] = useState<{ docId: number; fieldKey: string } | null>(null)
  const [docEditVal, setDocEditVal] = useState('')
  const [docSaving, setDocSaving] = useState(false)

  const startDocEdit = (docId: number, fieldKey: string, raw: unknown) => {
    setDocEdit({ docId, fieldKey })
    setDocEditVal(fmtFieldValue(raw))
  }
  const cancelDocEdit = () => {
    setDocEdit(null)
    setDocEditVal('')
  }
  const saveDocEdit = async () => {
    if (!docEdit) return
    setDocSaving(true)
    try {
      await submitFieldUpdate(docEdit.docId, docEdit.fieldKey, docEditVal)
      cancelDocEdit()
      message.success('已更新并自动重新核对')
    } catch {
      /* 拦截器已提示 */
    } finally {
      setDocSaving(false)
    }
  }

  const saveEdit = async () => {
    if (!editRow) return
    setSavingEdit(true)
    try {
      await submitFieldUpdate(editRow.docId, editRow.fieldKey, editValue)
      setEditRow(null)
      message.success('已更新并自动重新核对')
    } catch {
      /* 拦截器已提示 */
    } finally {
      setSavingEdit(false)
    }
  }

  // 统一的字段更新提交：弹窗编辑 + 单据字段复核内联编辑共用。
  // 后端在 PATCH 后会自动重跑规则核对，这里即时刷新详情/表格/结果。
  const submitFieldUpdate = async (docId: number, fieldKey: string, value: string) => {
    const updated = await api.updateDocFields(code, docId, [{ field_key: fieldKey, value }])
    setDetail(updated) // 后端已自动重跑核对
    patchFieldValue(docId, fieldKey, value) // 即时把规则明细表里的显示值换成新值
    await refreshResults() // 拉取最新核对统计/判定
  }

  // 规则表格里：把 detail 的某一比对取值渲染成「值 +（可编辑）+ 定位原文」
  const renderRuleValue = (row: RowData | undefined) => {
    if (!row) return <span className="muted">—</span>
    const editable = !!(row.source?.doc_id && row.source?.field_key)
    return (
      <div className="rule-value-cell">
        {row.label && <div className="rule-val-label">{row.label}</div>}
        <span className={row.flag === 'bad' ? 'badvalue' : undefined}>{row.value || '—'}</span>
        {editable && (
          <Tooltip title="更正该字段抓取值">
            <Button
              type="text"
              size="small"
              icon={<EditOutlined />}
              className="rule-edit-btn"
              onClick={() => openEdit(row)}
            />
          </Tooltip>
        )}
        {row.source?.pdf_file && (
          <Tooltip title="定位原文">
            <Button
              type="text"
              size="small"
              icon={<EyeOutlined />}
              className="rule-edit-btn"
              onClick={() => pdf.locateRow(row.source)}
            />
          </Tooltip>
        )}
      </div>
    )
  }

  // ======= 单据字段复核：按文件逐项改字段值 =======
  const docFieldsTab = (
    <>
      <Alert
        type="info"
        showIcon
        style={{ margin: '4px 0 12px' }}
        message="按单据文件逐项复核并更正字段抓取值。保存后系统将自动重新核对并刷新规则判定结果。"
      />
      {!detail || detail.documents.length === 0 ? (
        <Empty description="暂无单据" />
      ) : (
        <Collapse
          defaultActiveKey={detail.documents.map((d) => String(d.id))}
          items={detail.documents.map((doc: DocumentOut) => {
            const keys = Object.keys(doc.fields || {})
            const rows = keys.map((k) => ({ key: k, fieldKey: k, raw: doc.fields[k] }))
            const cols: ColumnsType<{ key: string; fieldKey: string; raw: unknown }> = [
              {
                title: '字段',
                dataIndex: 'fieldKey',
                width: 200,
                render: (k: string) => (
                  <span>
                    {fieldLabel(k)} <code className="rid">{k}</code>
                  </span>
                ),
              },
              {
                title: '识别值（可编辑）',
                dataIndex: 'raw',
                render: (raw: unknown, row) => {
                  const editing = docEdit?.docId === doc.id && docEdit?.fieldKey === row.fieldKey
                  if (editing) {
                    return (
                      <Space.Compact style={{ width: '100%' }}>
                        <Input
                          autoFocus
                          value={docEditVal}
                          onChange={(e) => setDocEditVal(e.target.value)}
                          onPressEnter={() => void saveDocEdit()}
                        />
                        <Button type="primary" loading={docSaving} onClick={() => void saveDocEdit()}>
                          保存
                        </Button>
                        <Button onClick={cancelDocEdit}>取消</Button>
                      </Space.Compact>
                    )
                  }
                  const text = fmtFieldValue(raw)
                  return (
                    <span className="rule-value-cell">
                      <span className={text ? undefined : 'muted'}>{text || '（空）'}</span>
                      <Tooltip title="更正该字段抓取值">
                        <Button
                          type="text"
                          size="small"
                          icon={<EditOutlined />}
                          className="rule-edit-btn"
                          onClick={() => startDocEdit(doc.id, row.fieldKey, raw)}
                        />
                      </Tooltip>
                    </span>
                  )
                },
              },
              {
                title: '置信度',
                width: 110,
                align: 'center',
                render: (_, row) => {
                  const c = doc.field_confidences?.[row.fieldKey]
                  if (c == null) return <span className="muted">—</span>
                  const pct = Math.round(c * 100)
                  const low = c < 0.8
                  return (
                    <Tag color={low ? 'error' : pct >= 95 ? 'success' : 'warning'}>
                      {pct}%
                    </Tag>
                  )
                },
              },
              {
                title: '原文定位',
                width: 120,
                align: 'center',
                render: (_, row) =>
                  doc.field_sources?.[row.fieldKey]?.bbox ? (
                    <Button
                      type="link"
                      size="small"
                      icon={<EyeOutlined />}
                      onClick={() => pdf.locateDocField(doc.id, row.fieldKey)}
                    >
                      定位原文
                    </Button>
                  ) : (
                    <span className="muted">—</span>
                  ),
              },
            ]
            return {
              key: String(doc.id),
              label: (
                <span>
                  <Tag style={{ marginRight: 8 }}>{doc.doc_code}</Tag>
                  <b>{typeLabel(doc.type_code)}</b>
                  {doc.pdf_file && <span className="muted" style={{ marginLeft: 8 }}>· {doc.pdf_file}</span>}
                  <Tag style={{ marginLeft: 8 }} color="default">
                    {keys.length} 个字段
                  </Tag>
                </span>
              ),
              extra: doc.pdf_file ? (
                <Button
                  type="link"
                  size="small"
                  icon={<EyeOutlined />}
                  onClick={(e) => {
                    e.stopPropagation()
                    pdf.viewDoc(doc.id)
                  }}
                >
                  查看原件
                </Button>
              ) : undefined,
              children: (
                <Table
                  rowKey="key"
                  columns={cols}
                  dataSource={rows}
                  size="small"
                  bordered
                  pagination={false}
                />
              ),
            }
          })}
        />
      )}
    </>
  )

  // 文件类型简短中文名（表头列名/sheet 标题用）
  const TYPE_CN: Record<string, string> = {
    FACILITY_LETTER: '授信函/FOL',
    DRAWDOWN_INSTRUCTION: '提款指令',
    PAYMENT_INSTRUCTION: '支付指令',
    COMMERCIAL_CONTRACT: '商业合同',
    COMMERCIAL_ORDER: '商业订单',
    WAYBILL: '运单',
    CUSTOMS_DECLARATION: '报关单',
    PROFORMA_INVOICE: '形式发票',
  }
  const typeCn = (code?: string) => (code ? TYPE_CN[code] || code : '')

  const sourceFromOperand = (operand: RuleResultOperand): FieldSource | null => {
    if (!operand.doc_id || !operand.field_key) return null
    const doc = detail?.documents.find((item) => item.id === operand.doc_id)
    if (!doc?.pdf_file) return null
    const fieldSource = doc.field_sources?.[operand.field_key]
    return {
      doc_id: doc.id,
      doc_code: doc.doc_code,
      type_code: doc.type_code,
      field_key: operand.field_key,
      pdf_file: doc.pdf_file,
      page: fieldSource?.page || 1,
      bbox: fieldSource?.bbox || [],
    }
  }

  const operandToRow = (operand: RuleResultOperand | undefined): RowData | undefined => {
    if (!operand) return undefined
    const source = sourceFromOperand(operand)
    return {
      key: operand.operand_no,
      label: operand.field_name || operand.field_key || '',
      value: operand.field_value ?? '',
      flag: '',
      source,
    }
  }

  const renderOperandCell = (operand: RuleResultOperand | undefined) => {
    if (!operand) return <span className="muted">—</span>
    return (
      <div className="rule-operand-cell">
        {(operand.doc_type || operand.doc_code) && (
          <div className="rule-doc-line">
            {typeCn(operand.doc_type || undefined)}
            {operand.doc_code && <span className="muted"> · {operand.doc_code}</span>}
          </div>
        )}
        {renderRuleValue(operandToRow(operand))}
      </div>
    )
  }

  // 全量 rule_result 一张表：比对字段 + 涉及文件字段值 + 比对规则 + 结果
  const ruleColumns = useMemo<ColumnsType<CheckResult>>(() => {
    const cols: ColumnsType<CheckResult> = [
      {
        title: '比对字段',
        width: 128,
        render: (_, r) => (
          <Tooltip title={r.rule_name}>
            <span className="rname-short">{r.operands?.[0]?.field_name || r.short_name || r.rule_name}</span>
          </Tooltip>
        ),
      },
      {
        title: '涉及文件及字段值',
        width: 220,
        render: (_, r) => (
          <div className="rule-operands-row">
            {(r.operands || []).map((operand) => (
              <div className="rule-operand-item" key={operand.operand_no}>
                {renderOperandCell(operand)}
              </div>
            ))}
          </div>
        ),
      },
      {
        title: '比对规则',
        width: 112,
        render: (_, r) => (
          <Tooltip title={r.why || r.rule_name}>
            <span className="rule-text-short">{r.rule_logic || r.rule_text || r.rule_name}</span>
          </Tooltip>
        ),
      },
      {
        title: '结果',
        dataIndex: 'status',
        width: 64,
        align: 'center',
        render: (s: string) => (
          <Tag color={checkType(s)} style={{ fontWeight: 600 }}>
            {checkText(s)}
          </Tag>
        ),
      },
    ]
    return cols
  }, [detail])

  const objectGraphPane = (
    <Card
      size="small"
      className="audit-col-card audit-side-card"
      title={
        <div className="card-head">
          <span>🔗 对象链路</span>
          <Button size="small" type="text" onClick={() => setLeftAuditCollapsed(true)}>
            收起
          </Button>
        </div>
      }
    >
      {detail ? (
        <ObjectGraph nodes={graph.nodes} supports={graph.supports} onView={(docId) => pdf.viewDoc(docId)} />
      ) : (
        <Empty description="加载中…" />
      )}
    </Card>
  )

  const ruleResultsPane = (
    <Card size="small" title="规则审核结果" className="audit-col-card">
      <div className="tab-head">
        {results.length ? (
          <Space size="large" wrap>
            <Statistic title="通过" value={counts.pass || 0} valueStyle={{ color: statColor.pass }} />
            <Statistic title="不通过" value={counts.fail || 0} valueStyle={{ color: statColor.fail }} />
            <Statistic title="提示" value={counts.warn || 0} valueStyle={{ color: statColor.warn }} />
            <Statistic title="合计" value={results.length} />
          </Space>
        ) : (
          <span className="muted">尚未核对</span>
        )}
      </div>

      {!canReview && (
        <Alert
          type="info"
          showIcon
          style={{ margin: '10px 0' }}
          message="核对结果在任务创建时已自动生成。如发现抓取内容有误，可在下方结果中点击字段旁的编辑图标更正，系统将自动重新核对。"
        />
      )}

      {!results.length ? (
        <Empty description="暂无核对结果" />
      ) : (
        <Table<CheckResult>
          className="rule-result-table"
          rowKey="rule_id"
          dataSource={results}
          size="small"
          bordered
          pagination={false}
          tableLayout="fixed"
          scroll={{ x: 524 }}
          rowClassName={(r) =>
            r.status === 'fail' ? 'rule-row-fail' : r.status === 'warn' ? 'rule-row-warn' : ''
          }
          columns={ruleColumns}
        />
      )}
    </Card>
  )

  const aiEventsPane = (
    <Card
      size="small"
      className="audit-col-card"
      title={
        <div className="card-head">
          <span>🚦 需处理项</span>
          <Space size={8}>
            {ai.openEvents.length > 0 && (
              <Button size="small" onClick={() => void ai.ackAll()}>
                全部知悉
              </Button>
            )}
            <Button size="small" type="text" onClick={() => setRightAuditCollapsed(true)}>
              收起
            </Button>
          </Space>
        </div>
      }
    >
      <div className="ai-head compact">
        <div className="ai-status">
          <Tag color={aiStatusTag.color}>{aiStatusTag.label}</Tag>
          {ai.started && (
            <span className="muted">
              风险 {ai.counts.risk || 0} · 人工 {ai.counts.manual || 0} · 失败 {ai.counts.failure || 0}
            </span>
          )}
        </div>
        {canReview && (
          <Space size={8} wrap>
            <Button
              type="primary"
              size="small"
              icon={<FileDoneOutlined />}
              loading={ai.aiRunning}
              disabled={ai.aiRunning}
              onClick={() => void ai.aiStart()}
            >
              {ai.started ? '重新智能处理' : '开始智能处理'}
            </Button>
          </Space>
        )}
      </div>

      <Alert
        type="info"
        showIcon
        style={{ margin: '4px 0 12px' }}
        message="系统调用智能审核服务产出风险事件、人工处理事件、执行失败事件，请审核人逐项处置。"
      />

      {!ai.started ? (
        <Empty description={canReview ? '点击「开始智能处理」启动智能审核' : '等待审核人启动智能审核'} />
      ) : !ai.events.length ? (
        <Empty description="智能审核未发现需处理项" />
      ) : (
        ai.events.map((e: ReviewEvent) => (
          <div key={e.id} className={`pend ${e.event_type}${ai.resolved[e.id] ? ' resolved' : ''}`}>
            <div className="pend-top">
              <Tag
                color={
                  e.event_type === 'risk'
                    ? 'error'
                    : e.event_type === 'failure'
                    ? 'volcano'
                    : 'processing'
                }
              >
                {EVENT_TYPE_NAME[e.event_type]}
              </Tag>
              <span className="pend-name">{e.title}</span>
              {e.severity && <Tag>{SEVERITY_NAME[e.severity] || e.severity}</Tag>}
              {e.dimension && (
                <Tag>
                  {e.dimension}
                  {DIMENSION_NAME[e.dimension] ? ` · ${DIMENSION_NAME[e.dimension]}` : ''}
                </Tag>
              )}
              <Button
                size="small"
                type="link"
                className="pend-assistant-btn"
                onClick={() => navigate(`/tasks/${encodeURIComponent(code)}/assistant/${encodeURIComponent(e.id)}`)}
              >
                智慧助手
              </Button>
            </div>
            {e.description && <div className="pend-why">{e.description}</div>}
            {e.suggestion && <div className="pend-sug">建议：{e.suggestion}</div>}

            {!ai.resolved[e.id] && canReview ? (
              <>
                <Input.TextArea
                  value={ai.pendComment[e.id] || ''}
                  rows={2}
                  placeholder="审核意见（可选，将记入处置记录）"
                  style={{ margin: '8px 0' }}
                  onChange={(ev) => ai.setPendCommentFor(e.id, ev.target.value)}
                />
                <div className="pend-act">
                  <Button size="small" type="primary" onClick={() => void ai.resolve(e, 'accept')}>
                    确认无问题
                  </Button>
                  <Button size="small" onClick={() => void ai.resolve(e, 'keep')}>
                    保留异常
                  </Button>
                  <Button size="small" onClick={() => void ai.resolve(e, 'ack')}>
                    已知悉
                  </Button>
                </div>
              </>
            ) : ai.resolved[e.id] ? (
              <div className={`pend-done ${ai.resolved[e.id]}`}>{ai.resolvedLabel(e.id)}</div>
            ) : (
              <div className="pend-done ack">待审核人处置</div>
            )}
          </div>
        ))
      )}
    </Card>
  )

  // ======= Tab 2：智能审核（对象链路 + 规则结果 + 需处理项） =======
  const intelligentAuditTab = (
    <div
      className={`intelligent-audit-grid${leftAuditCollapsed ? ' left-collapsed' : ''}${
        rightAuditCollapsed ? ' right-collapsed' : ''
      }`}
    >
      <aside className="audit-panel audit-panel-left">
        {leftAuditCollapsed ? (
          <button className="audit-side-rail" type="button" onClick={() => setLeftAuditCollapsed(false)}>
            <span>对象链路</span>
          </button>
        ) : (
          objectGraphPane
        )}
      </aside>
      <main className="audit-panel audit-panel-main">{ruleResultsPane}</main>
      <aside className="audit-panel audit-panel-right">
        {rightAuditCollapsed ? (
          <button className="audit-side-rail" type="button" onClick={() => setRightAuditCollapsed(false)}>
            <span>需处理项</span>
            {ai.openEvents.length > 0 && <Badge count={ai.openEvents.length} color="orange" />}
          </button>
        ) : (
          aiEventsPane
        )}
      </aside>
    </div>
  )

  // ======= Tab 3：最终结果 =======
  const attachColumns: ColumnsType<DocumentOut> = [
    { title: '单据号', dataIndex: 'doc_code', width: 150 },
    { title: '类型', render: (_, row) => typeLabel(row.type_code), width: 120 },
    {
      title: '原件',
      width: 90,
      align: 'center',
      render: (_, row) => (row.pdf_file ? <Tag color="success">PDF</Tag> : <Tag>无</Tag>),
    },
    {
      title: '操作',
      width: 170,
      align: 'center',
      render: (_, row) =>
        row.pdf_file ? (
          <Space size={4}>
            <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => pdf.viewDoc(row.id)}>
              查看
            </Button>
            <Button type="link" size="small" icon={<DownloadOutlined />} onClick={() => downloadDoc(row)}>
              下载
            </Button>
          </Space>
        ) : (
          <span className="muted">—</span>
        ),
    },
  ]

  const attachmentsCard = (
    <Card
      size="small"
      title={
        <div className="attach-head">
          <span>
            <PaperClipOutlined style={{ verticalAlign: -2 }} /> 附件证据链
          </span>
          <Checkbox
            checked={includeAttachments}
            onChange={(e) => setIncludeAttachments(e.target.checked)}
          >
            在邮件正文中列出附件清单
          </Checkbox>
        </div>
      }
    >
      {!detail?.documents?.length ? (
        <Empty description="本任务暂无单据" imageStyle={{ height: 60 }} />
      ) : (
        <Table
          rowKey="id"
          columns={attachColumns}
          dataSource={detail.documents}
          size="small"
          bordered
          pagination={false}
        />
      )}
      <p className="attach-tip">
        共 {attachableDocs.length} 份可随附原件。回复邮件时请将上述 PDF 作为附件一并发送给经办人。
      </p>
    </Card>
  )

  const finalTab = (
    <Row gutter={16} align="top">
      {canReview && (
        <Col span={14}>
          <Card size="small" title="回复邮件草稿">
            <Form labelCol={{ flex: '72px' }} labelAlign="left">
              <Form.Item label="收件人">
                <Input value={mail.to} onChange={(e) => setMail({ ...mail, to: e.target.value })} />
              </Form.Item>
              <Form.Item label="主题">
                <Input value={mail.subject} onChange={(e) => setMail({ ...mail, subject: e.target.value })} />
              </Form.Item>
              <Form.Item label="正文">
                <Input.TextArea
                  value={mail.body}
                  rows={14}
                  onChange={(e) => setMail({ ...mail, body: e.target.value })}
                />
              </Form.Item>
              <Form.Item label="改进意见">
                <Input.TextArea
                  value={summaryFeedback}
                  rows={3}
                  placeholder="例如：语气更正式、补充不通过项处理建议、强调附件清单等"
                  onChange={(e) => setSummaryFeedback(e.target.value)}
                />
              </Form.Item>
            </Form>
            <div style={{ textAlign: 'right' }}>
              <Space>
                <Button icon={<ReloadOutlined />} loading={summaryGenerating} onClick={() => void regenerateMail()}>
                  重新生成
                </Button>
                <Button type="primary" icon={<SendOutlined />} onClick={() => void copyMail()}>
                  复制邮件内容
                </Button>
              </Space>
            </div>
          </Card>
        </Col>
      )}

      <Col span={canReview ? 10 : 24}>
        <Card size="small" title="审核决定">
          {canReview ? (
            <>
              <Alert
                type={counts.fail ? 'error' : 'success'}
                showIcon
                style={{ marginBottom: 14 }}
                message={
                  counts.fail
                    ? `存在 ${counts.fail} 项不通过，建议退回要求补件`
                    : '未发现不通过项，可审核通过'
                }
              />
              <Input.TextArea
                value={comment}
                rows={4}
                placeholder="审核意见 / 补件说明（将同步给经办人）"
                style={{ marginBottom: 12 }}
                onChange={(e) => setComment(e.target.value)}
              />
              <Button
                danger
                type="primary"
                style={{ width: '100%', marginBottom: 10 }}
                icon={<RollbackOutlined />}
                loading={acting}
                onClick={() => void doReturn()}
              >
                退回补件（催促经办人）
              </Button>
              <Button
                type="primary"
                style={{ width: '100%', background: 'var(--green)', borderColor: 'var(--green)' }}
                icon={<CheckOutlined />}
                loading={acting}
                onClick={() => void doComplete()}
              >
                审核通过，归档
              </Button>
            </>
          ) : canSupplement ? (
            <>
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 14 }}
                message="审核人已退回，请根据下方补件意见更正字段或补充材料后提交。"
              />

              {detail?.review_comment && (
                <Card
                  size="small"
                  style={{ marginBottom: 14 }}
                  title={
                    <span>
                      <RollbackOutlined style={{ verticalAlign: -2 }} /> 审核人退回意见
                    </span>
                  }
                >
                  <div className="supp-comment">{detail.review_comment}</div>
                </Card>
              )}

              <Card size="small" style={{ marginBottom: 14 }} title="✏️ 字段补充 / 更正">
                <Form layout="vertical">
                  {detail!.documents.map((d) => (
                    <div key={d.id} className="supp-doc">
                      <div className="supp-doc-head">
                        <Tag>{d.doc_code}</Tag>
                        <span className="supp-doc-type">{typeLabel(d.type_code)}</span>
                      </div>
                      <Row gutter={12}>
                        {Object.entries(d.fields).map(([key, val]) => (
                          <Col span={12} key={key}>
                            <Form.Item label={key} style={{ marginBottom: 12 }}>
                              <Input
                                size="small"
                                value={supp.fieldVal(d.doc_code, key, val)}
                                onChange={(e) => supp.setField(d.doc_code, key, e.target.value)}
                              />
                            </Form.Item>
                          </Col>
                        ))}
                      </Row>
                    </div>
                  ))}
                </Form>
              </Card>

              <Card
                size="small"
                style={{ marginBottom: 14 }}
                title={
                  <span>
                    <PaperClipOutlined style={{ verticalAlign: -2 }} /> 补充文件
                  </span>
                }
              >
                <Space>
                  <Button
                    size="small"
                    icon={<PaperClipOutlined />}
                    onClick={() => {
                      const name = window.prompt('输入要补充的文件名（仅登记文件名）')
                      if (name) supp.setSuppFileList([...supp.suppFileList, { name }])
                    }}
                  >
                    选择要补充的文件
                  </Button>
                </Space>
                {supp.suppFileList.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    {supp.suppFileList.map((f, i) => (
                      <Tag
                        key={i}
                        closable
                        onClose={() => supp.setSuppFileList(supp.suppFileList.filter((_, j) => j !== i))}
                        style={{ marginBottom: 4 }}
                      >
                        {f.name}
                      </Tag>
                    ))}
                  </div>
                )}
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                  可补充审核人要求的缺失单据（仅登记文件名，随补件说明一并提交）。
                </div>
              </Card>

              <Input.TextArea
                value={supp.suppNote}
                rows={3}
                placeholder="补件说明（说明本次补充/更正了什么，将同步给审核人）"
                style={{ marginBottom: 12 }}
                onChange={(e) => supp.setSuppNote(e.target.value)}
              />
              <Button
                type="primary"
                style={{ width: '100%' }}
                icon={<SendOutlined />}
                loading={supp.supping}
                onClick={() => void supp.doSupplement()}
              >
                提交补件（转交审核人复核）
              </Button>
            </>
          ) : (
            <Result
              status={detail?.status === 'completed' ? 'success' : 'info'}
              title={statusText(detail?.status || '', role)}
              subTitle={
                detail?.status === 'completed' ? '任务已审核通过并归档' : '审核进行中，请等待审核人处理'
              }
            />
          )}
        </Card>
        <div style={{ marginTop: 16 }}>{attachmentsCard}</div>
      </Col>
    </Row>
  )

  const tabItems = [
    {
      key: 'fields',
      label: (
        <span className="tab-label">
          <EditOutlined /> 单据字段复核
          <Badge count={detail?.documents.length || 0} color="blue" showZero={false} />
        </span>
      ),
      children: docFieldsTab,
    },
    {
      key: 'ai',
      label: (
        <span className="tab-label">
          ✨ 智能审核
          {counts.fail > 0 && <Badge count={counts.fail} />}
          {ai.openEvents.length > 0 && <Badge count={ai.openEvents.length} color="orange" />}
        </span>
      ),
      children: intelligentAuditTab,
    },
    {
      key: 'final',
      label: (
        <span className="tab-label">
          <MailOutlined /> {canReview ? '最终结果（回复邮件）' : '最终结果'}
        </span>
      ),
      children: finalTab,
    },
  ]

  return (
    <div>
      <div
        className="page-head"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 12 }}
      >
        <div>
          <div className="title-row">
            <Button type="text" icon={<ArrowLeftOutlined />} onClick={() => navigate('/dashboard')}>
              返回工作台
            </Button>
            <h2>{code}</h2>
            {(counts.fail > 0 || counts.warn > 0) && (
              <Tag color={counts.fail > 0 ? 'error' : 'warning'} className="hdr-redline">
                <Badge color={counts.fail > 0 ? 'red' : 'orange'} />
                {counts.fail > 0 && `存在 ${counts.fail} 项红线`}
                {counts.fail > 0 && counts.warn > 0 && ' · '}
                {counts.warn > 0 && `${counts.warn} 项待复核`}
              </Tag>
            )}
            {detail?.customer_name && (
              <span className="hdr-customer">客户：{detail.customer_name}</span>
            )}
            {detail && <Tag color={statusType(detail.status)}>{statusText(detail.status, role)}</Tag>}
          </div>
          {detail && (
            <div className="hdr-facts">
              {graph.headerFacts.contractNo && (
                <span className="hf">合同号 <b>{graph.headerFacts.contractNo}</b></span>
              )}
              {graph.headerFacts.facilityAmount && (
                <span className="hf">额度 <b>{graph.headerFacts.facilityAmount}</b></span>
              )}
              {graph.headerFacts.purpose && (
                <span className="hf">用途 <b>{graph.headerFacts.purpose}</b></span>
              )}
              {graph.headerFacts.rate && (
                <span className="hf">利率 <b>{graph.headerFacts.rate}</b></span>
              )}
              {(graph.headerFacts.termStart || graph.headerFacts.termEnd) && (
                <span className="hf">
                  期限 <b>{graph.headerFacts.termStart ?? '—'} ~ {graph.headerFacts.termEnd ?? '—'}</b>
                </span>
              )}
              <span className="hf">
                提款金额 <b>{detail.drawdown_currency} {fmt(detail.drawdown_amount)}</b>
              </span>
              {graph.headerFacts.drawdownDate && (
                <span className="hf">放款日 <b>{graph.headerFacts.drawdownDate}</b></span>
              )}
              {graph.headerFacts.maturityDate && (
                <span className="hf">到期日 <b>{graph.headerFacts.maturityDate}</b></span>
              )}
              <span className="hf muted">单据 {detail.documents.length} 份</span>
            </div>
          )}
        </div>
      </div>

      <Card loading={loading}>
        <Tabs defaultActiveKey={canReview ? 'ai' : 'fields'} items={tabItems} />
      </Card>

      <PdfSourceViewer visible={pdf.pdfVisible} source={pdf.pdfSource} onClose={pdf.close} />

      {/* 字段更正弹窗（经办人/审核人皆可） */}
      <Modal
        title={`更正字段：${editRow?.label ?? ''}`}
        open={!!editRow}
        onCancel={() => setEditRow(null)}
        onOk={() => void saveEdit()}
        confirmLoading={savingEdit}
        okText="保存并重新核对"
        cancelText="取消"
        destroyOnHidden
      >
        <p className="muted" style={{ marginBottom: 8 }}>
          修改抓取到的识别值。保存后系统将自动重新核对并刷新判定结果。
        </p>
        <Input
          value={editValue}
          onChange={(e) => setEditValue(e.target.value)}
          onPressEnter={() => void saveEdit()}
          placeholder="请输入正确的值"
          autoFocus
        />
      </Modal>
    </div>
  )
}
