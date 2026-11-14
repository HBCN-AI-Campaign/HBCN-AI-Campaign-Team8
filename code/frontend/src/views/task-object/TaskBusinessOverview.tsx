import type { BusinessReviewRun, CheckResult, DocumentOut, FieldSource, TaskDetail } from '@/types'
import { typeLabel } from '@/utils'
import { fieldValueText, moneyText } from '@/parsing/fieldRowsText'
import { savedFieldLabel } from '@/parsing/FieldEvidenceEditor'
import { findingsForScopeWithChecks, highestRisk, riskLabels } from './reviewRisk'
import { highestRuleBaseRisk, ruleIdsForScope } from './ruleBaseRisk'
import PaymentReviewSummary from './PaymentReviewSummary'
import './TaskBusinessOverview.css'

export interface TaskBusinessOverviewProps {
  detail: TaskDetail | null
  selectedDocumentId: number | null
  selectedField: { docId: number; fieldKey: string; label: string } | null
  review: BusinessReviewRun | null
  checks: CheckResult[]
  loading?: boolean
  onSelectField: (document: DocumentOut, fieldKey: string, label: string) => void
  onSelectDocument: (document: DocumentOut) => void
  onViewDocument: (docId: number) => void
  onLocateEvidence?: (source: FieldSource) => void
  onSelectFinding?: (findingId: string) => void
  onSelectFindings?: (findingIds: string[]) => void
  paymentMaterialIds?: Map<number, number[]>
  onRefresh?: () => void
  refreshing?: boolean
  onExport?: () => void
  exporting?: boolean
  exportDisabled?: boolean
  retrySlotId?: string
}

const labels: Record<string, string> = {
  borrower: '借款人', borrower_name: '借款人', lender_branch: '贷款人分行', seller: '卖方/发货人', buyer: '买方/收货人',
  remitter_name: '汇款人', payee: '收款人', facility: '授信品种', tranche: '拟使用授信段', amount: '金额', currency: '币种',
  facility_amount: '授信额度', allowed_currencies: '允许币种', utilization_currency: '可提用币种',
  payment_account: '放款账号', payee_account: '收款账号', payee_bank_name: '收款银行名称', payee_bank_code: '收款银行代号',
  payee_bank_country: '收款行国家', date: '单据日期', application_date: '申请日期', drawdown_date: '拟提款日',
  payment_date: '付款日期', debit_date: '扣款日期', maturity_date: '到期日', facility_letter_date: '授信函日期', shipment_date: '装运日',
  purpose: '用途', interest_period: '利息期', interest_rate: '贷款利率', term: '授信期限', disbursement_method: '放款方式',
  commitment: '承诺内容', payment_terms: '付款条款', contract_no: '合同号', order_no: '订单号', invoice_no: '发票号',
  bill_of_lading_no: '提单号', proforma_invoice_no: '形式发票号', goods_or_service: '标的货物/服务',
  quantity: '数量', quantity_unit: '数量单位', unit_price: '单价', price_unit: '计价单位', line_items: '货物明细',
  country_of_departure: '启运国', destination: '目的地', net_weight: '净重', gross_weight: '毛重', weight_unit: '重量单位',
  package_count: '包装件数', package_unit: '包装单位', amount_in_words: '金额大写', transaction_remark: '交易附言',
  tranches: '授信段明细', borrower_allocations: '借款人授信分配',
}
const requiredDrawdown = ['borrower', 'amount', 'currency', 'payment_account', 'date', 'drawdown_date', 'maturity_date', 'purpose', 'interest_period', 'interest_rate', 'disbursement_method']
const overviewKeys = new Set(['borrower', 'borrower_name', 'facility', 'amount', 'currency', 'drawdown_date', 'purpose'])
const facilityOverviewKeys = new Set([
  'borrower', 'lender_branch', 'facility', 'facility_amount', 'allowed_currencies',
  'utilization_currency', 'term', 'purpose', 'date', 'tranches',
])
const groups = ['主体', '金额与账户', '日期', '条款']
const subject = new Set(['borrower', 'borrower_name', 'lender_branch', 'seller', 'buyer', 'remitter_name', 'payee', 'contract_no', 'order_no', 'invoice_no', 'bill_of_lading_no', 'proforma_invoice_no'])
function groupFor(key: string) {
  if (subject.has(key)) return '主体'
  if (/date$/.test(key)) return '日期'
  if (/amount|currency|currencies|account|bank|unit_price|price_unit/.test(key)) return '金额与账户'
  return '条款'
}
function auditFor(doc: DocumentOut, key: string) {
  return (doc.fields?._parsing_current ?? doc.fields?._parsing)?.fields?.[key]
}
function valueFor(doc: DocumentOut, key: string): unknown {
  const decision = doc.field_decisions?.[key]
  if (decision && Object.prototype.hasOwnProperty.call(decision, 'value')) return decision.value
  if (Object.prototype.hasOwnProperty.call(doc.fields ?? {}, key)) return doc.fields[key]
  const audit = auditFor(doc, key)
  return audit?.final_value ?? decision?.effective_value ?? audit?.effective_value ?? audit?.machine?.effective_value ?? audit?.machine?.value
}
function labelFor(doc: DocumentOut, key: string) {
  const label = doc.type_code === 'PROFORMA_INVOICE' && key === 'payee_bank_country'
    ? savedFieldLabel(doc, key) : auditFor(doc, key)?.machine?.label
  if (label && label !== key) return String(label)
  if (key === 'date' && doc.type_code === 'DRAWDOWN_INSTRUCTION') return '申请日期'
  if (key === 'payment_account' && doc.type_code === 'PAYMENT_INSTRUCTION') return '汇款人账号'
  return labels[key] ?? '其他识别字段'
}
function textFor(doc: DocumentOut, key: string) {
  const value = valueFor(doc, key)
  if (value == null || value === '' || (Array.isArray(value) && !value.length)) return '未识别'
  return /^(amount|facility_amount|unit_price)$/.test(key) ? moneyText(value) : fieldValueText(key, value) || '未识别'
}
function keysFor(doc: DocumentOut) {
  const keys = new Set([...Object.keys(doc.fields ?? {}), ...Object.keys(doc.field_decisions ?? {}),
    ...Object.keys((doc.fields?._parsing_current ?? doc.fields?._parsing)?.fields ?? {})].filter(key => !key.startsWith('_')))
  if (doc.type_code === 'DRAWDOWN_INSTRUCTION') {
    for (const key of requiredDrawdown) if (key !== 'borrower' || !keys.has('borrower_name')) keys.add(key)
  }
  return [...keys]
}
function overviewFieldsFor(doc: DocumentOut) {
  const fields = keysFor(doc).filter(key => overviewKeys.has(key))
  return fields.filter(key => key !== 'borrower' || !fields.includes('borrower_name'))
}

export default function TaskBusinessOverview({ detail, selectedDocumentId, selectedField, review, checks, loading,
  onSelectField, onSelectDocument, onViewDocument, onLocateEvidence, onSelectFinding, onSelectFindings,
  paymentMaterialIds, onRefresh, refreshing, onExport, exporting, exportDisabled, retrySlotId }: TaskBusinessOverviewProps) {
  const selected = detail?.documents.find(doc => doc.id === selectedDocumentId)
  const drawdowns = detail?.documents.filter(doc => doc.type_code === 'DRAWDOWN_INSTRUCTION') ?? []
  const facilities = detail?.documents.filter(doc => doc.type_code === 'FACILITY_LETTER') ?? []
  const documents = selectedDocumentId == null ? drawdowns : selected ? [selected] : []
  const payments = detail?.documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION') ?? []
  const findings = review?.is_current ? review.findings : []
  const showPayments = selectedDocumentId == null || selected?.type_code === 'DRAWDOWN_INSTRUCTION'
  const overviewDrawdowns = selectedDocumentId == null ? drawdowns : selected && selected.type_code === 'DRAWDOWN_INSTRUCTION' ? [selected] : []
  const overviewFacilities = selectedDocumentId == null ? facilities : selected?.type_code === 'FACILITY_LETTER' ? [selected] : []
  const overviewPayments = showPayments ? payments : selected && selected.type_code === 'PAYMENT_INSTRUCTION' ? [selected] : []
  const overviewKeysByDocument = new Map<number, Set<string>>()
  for (const doc of overviewDrawdowns) overviewKeysByDocument.set(doc.id, new Set(overviewFieldsFor(doc)))
  for (const doc of overviewFacilities) {
    overviewKeysByDocument.set(doc.id, new Set(keysFor(doc).filter(key =>
      facilityOverviewKeys.has(key) && textFor(doc, key) !== '未识别')))
  }
  const paymentOverviewKeys = ['remitter_name', 'payee', 'amount', 'currency', 'payment_date', 'purpose']
  for (const doc of overviewPayments) overviewKeysByDocument.set(doc.id, new Set(paymentOverviewKeys))
  function field(doc: DocumentOut, key: string, compact = false) {
    const label = labelFor(doc, key)
    const related = findingsForScopeWithChecks(findings, checks, { docId: doc.id, fieldKey: key })
    const risk = highestRisk(related)
    const relatedRuleIds = [...new Set([...ruleIdsForScope(checks, { docId: doc.id, fieldKey: key }), ...related.map(finding => finding.rule_id)])]
    const baseRisk = highestRuleBaseRisk(relatedRuleIds)
    const active = selectedField?.docId === doc.id && selectedField.fieldKey === key
    const text = textFor(doc, key)
    const long = text.length > 180
    const buttonRiskClass = `tbo-risk-${risk ?? baseRisk ?? 'unrated'}`
    const riskText = risk ? `AI ${riskLabels[risk]}` : baseRisk ? `规则基准 ${riskLabels[baseRisk]} · AI待判定` : 'AI待判定'
    const button = <button type="button" key={key} className={`tbo-field ${buttonRiskClass}${active ? ' is-selected' : ''}`}
      title={`查看关联核对 · ${riskText}`}
      aria-pressed={active} onClick={() => onSelectField(doc, key, label)}>
      <span className="tbo-label">{label}</span><span className="tbo-value">{long ? `${text.slice(0, 160)}…` : text}</span>
    </button>
    return long && !compact ? <div className="tbo-long-field" key={key}>
      {button}<details><summary>展开{label}全文</summary><p>{text}</p></details>
    </div> : button
  }
  return <section className="tbo" aria-label="业务概览" aria-busy={loading}>
    <header className="tbo-heading"><strong>概览</strong><span>{selected ? `${typeLabel(selected.type_code)} · ${selected.doc_code}` : selectedDocumentId == null ? '全案' : '材料不可用'}</span>
      {selected && <button type="button" className="tbo-original" disabled={!selected.pdf_file} onClick={() => onViewDocument(selected.id)}>{selected.pdf_file ? '查看原件' : '无原件'}</button>}
    </header>
    <div className="tbo-body">
      {(overviewFacilities.length > 0 || overviewDrawdowns.length > 0 || overviewPayments.length > 0 || (detail && selectedDocumentId == null && !drawdowns.length)) &&
        <section className="tbo-business-overview" aria-label="业务概况">
          <h2>业务概况</h2>
          {overviewFacilities.map(doc => {
            const keys = [...(overviewKeysByDocument.get(doc.id) ?? [])]
            return keys.length > 0 ? <article key={doc.id} className="tbo-overview-facility">
              <div className="tbo-document-heading"><strong>{typeLabel(doc.type_code)}</strong><span>{doc.doc_code}</span></div>
              <div className="tbo-fields">{keys.map(key => field(doc, key))}</div>
            </article> : null
          })}
          {overviewDrawdowns.map(doc => {
            const keys = overviewFieldsFor(doc)
            return <article key={doc.id} className="tbo-overview-drawdown">
              <div className="tbo-document-heading"><strong>{typeLabel(doc.type_code)}</strong><span>{doc.doc_code}</span></div>
              <div className="tbo-fields">{keys.map(key => field(doc, key))}</div>
            </article>
          })}
          {detail && selectedDocumentId == null && !drawdowns.length &&
            <p className="tbo-fallback">任务信息（非材料字段）：借款人 {detail.borrower || '未识别'} · 提款金额 {detail.drawdown_amount == null ? '未识别' : `${detail.drawdown_currency || ''} ${moneyText(detail.drawdown_amount)}`}</p>}
          {overviewPayments.length > 0 && <div className="tbo-payments"><h3>支付概况 <span>{overviewPayments.length} 份支付指令材料</span></h3>
            <div className="tbo-table-wrap"><table><thead><tr><th>支付材料</th><th>汇款人</th><th>收款人</th><th>金额 / 币种</th><th>付款日期</th><th>用途</th></tr></thead>
              <tbody>{overviewPayments.map(doc => <tr key={doc.id}><td><button type="button" className="tbo-payment-link" onClick={() => onSelectDocument(doc)}>{doc.doc_code || typeLabel(doc.type_code)}</button></td>
                {['remitter_name', 'payee', 'amount', 'payment_date', 'purpose'].map(key => <td key={key}>
                  {key === 'amount' ? <div className="tbo-money-cell">{field(doc, key, true)}{field(doc, 'currency', true)}</div> : field(doc, key, true)}
                </td>)}
              </tr>)}</tbody></table></div>
          </div>}
        </section>}
      <PaymentReviewSummary documents={detail?.documents ?? []} review={review} checks={checks}
        selectedDocumentId={selectedDocumentId} onViewDocument={onViewDocument} onSelectDocument={onSelectDocument}
        onLocateEvidence={onLocateEvidence} onSelectFinding={onSelectFinding} onSelectFindings={onSelectFindings}
        paymentMaterialIds={paymentMaterialIds} onRefresh={onRefresh} refreshing={refreshing}
        onExport={onExport} exporting={exporting} exportDisabled={exportDisabled} retrySlotId={retrySlotId} />
      <details className="tbo-trace">
        <summary>字段关联追溯 · 识别值与关联检查</summary>
      {loading && <p className="tbo-note" role="status">正在加载业务材料…</p>}
      {!loading && !detail && <p className="tbo-note">暂无任务材料</p>}
      {review && !review.is_current && <p className="tbo-note">审核结果非当前材料版本，字段风险暂未评定。</p>}
      {detail && !documents.length && <p className="tbo-note">{selectedDocumentId == null ? '暂无提款指令材料' : '当前材料不存在或已移除'}</p>}
      {documents.map(doc => <article key={doc.id} className="tbo-document">
        <div className="tbo-document-heading"><h2>{typeLabel(doc.type_code)}</h2><span>{doc.doc_code}</span>
          {!selected && <button type="button" className="tbo-original" disabled={!doc.pdf_file} onClick={() => onViewDocument(doc.id)}>{doc.pdf_file ? '查看原件' : '无原件'}</button>}
        </div>
        {groups.map(group => { const overviewKeysForDocument = overviewKeysByDocument.get(doc.id) ?? new Set<string>()
          const keys = keysFor(doc).filter(key => groupFor(key) === group && !overviewKeysForDocument.has(key))
          return keys.length ? <div className="tbo-group" key={group}><h3>{group}</h3><div className="tbo-fields">{keys.map(key => field(doc, key))}</div></div> : null
        })}
        {!keysFor(doc).some(key => !overviewKeysByDocument.get(doc.id)?.has(key)) && <p className="tbo-note">暂无其他字段关联追溯</p>}
      </article>)}
      </details>
    </div>
  </section>
}
