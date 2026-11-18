import type { DocumentOut, TaskDetail } from '@/types'
import { currentDocumentField } from '@/parsing/goodsFieldSummary'
import { fieldValueText } from '@/parsing/fieldRowsText'
import './CaseBusinessIntro.css'

export function businessFact(document: DocumentOut, key: string): string {
  const text = fieldValueText(key, currentDocumentField(document, key)).trim()
  return text === '未识别' ? '' : text
}

/** Keep short saved facts intact, including decimal points; never infer a goods category. */
export function briefPurpose(document: DocumentOut): string {
  const purpose = businessFact(document, 'purpose')
  if (!purpose) return '用途未提供'
  return purpose.length <= 60 && !/[\r\n]/u.test(purpose)
    ? `用于${purpose.replace(/[。；;]+$/u, '')}` : '用途详见指令'
}

export function paymentFact(document: DocumentOut, index: number): string {
  return `第${index + 1}笔支付：${businessFact(document, 'remitter_name') || '付款人未识别'} → ${businessFact(document, 'payee') || '收款人未识别'}，${businessFact(document, 'currency') || '币种未识别'} ${businessFact(document, 'amount') || '金额未识别'}，${briefPurpose(document)}。`
}

/** Case facts are independent of review availability, outcome and the selected document. */
export default function CaseBusinessIntro({ detail }: { detail: TaskDetail | null }) {
  if (!detail) return null
  const drawdowns = detail.documents.filter(doc => doc.type_code === 'DRAWDOWN_INSTRUCTION')
  const payments = detail.documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION')
  const customer = detail.customer_name || detail.customer_name_zh || detail.customer_name_en || detail.borrower
  return <section className="case-business-intro" aria-label="案情概览">
    <h3>案情概览</h3>
    <p>建单客户：{customer || '未提供'}。</p>
    {drawdowns.length ? drawdowns.map((doc, index) => {
      const maturity = businessFact(doc, 'maturity_date')
      const period = businessFact(doc, 'interest_period')
      return <p key={doc.id}>{drawdowns.length > 1 ? `第${index + 1}份提款` : '本次提款'}：{businessFact(doc, 'currency') || '币种未识别'} {businessFact(doc, 'amount') || '金额未识别'}{period ? `，利息期 ${period}` : ''}{maturity ? `，到期日 ${maturity}` : ''}，{briefPurpose(doc)}。</p>
    }) : <p>建单提款：{detail.drawdown_currency || '币种未提供'} {detail.drawdown_amount ?? '金额未提供'}；尚无提款指令事实。</p>}
    {payments.map((doc, index) => <p key={doc.id}>{paymentFact(doc, index)}</p>)}
    {!payments.length && <p>支付指令未提供。</p>}
  </section>
}
