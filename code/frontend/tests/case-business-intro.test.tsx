import { afterEach, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import type { DocumentOut, TaskDetail } from '@/types'
import CaseBusinessIntro from '@/views/task-object/CaseBusinessIntro'

afterEach(cleanup)
const detail = (documents: DocumentOut[]) => ({ customer_name: '建单客户', borrower: '任务名称',
  drawdown_amount: '旧任务金额', documents }) as TaskDetail
const doc = (id: number, type_code: string, fields: Record<string, unknown>, extra = {}) =>
  ({ id, type_code, fields, ...extra }) as DocumentOut

it('shows case facts without a review, separates application identity, and numbers multiple payments', () => {
  render(<CaseBusinessIntro detail={detail([
    doc(1, 'DRAWDOWN_INSTRUCTION', { borrower: '原件借款人', amount: '12000.50', currency: 'USD', interest_period: '3个月', maturity_date: '2027-02-18', purpose: '营运资金' }),
    doc(2, 'PAYMENT_INSTRUCTION', { remitter_name: '付款人A', payee: '收款人B', currency: 'USD', amount: '2000.50', purpose: '设备货款' }),
    doc(3, 'PAYMENT_INSTRUCTION', { remitter_name: '付款人C', payee: '收款人D', currency: 'EUR', amount: '600', purpose: '服务费' }),
  ])} />)
  expect(screen.getByText('建单客户：建单客户。')).toBeTruthy()
  expect(screen.getByText('本次提款：USD 12000.50，利息期 3个月，到期日 2027-02-18，用于营运资金。')).toBeTruthy()
  expect(screen.getByText('第1笔支付：付款人A → 收款人B，USD 2000.50，用于设备货款。')).toBeTruthy()
  expect(screen.getByText('第2笔支付：付款人C → 收款人D，EUR 600，用于服务费。')).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByRole('button')).toBeNull()
})

it('reads manual working values, preserves explicit clearing and does not leak long purpose inventories', () => {
  render(<CaseBusinessIntro detail={detail([
    doc(1, 'DRAWDOWN_INSTRUCTION', { amount: '旧金额' }, { field_decisions: { amount: { working_value: '850.00', value: '旧决策金额' } } }),
    doc(2, 'PAYMENT_INSTRUCTION', { payee: '旧收款人', purpose: '旧用途', currency: 'USD', amount: '1.25' },
      { field_decisions: { payee: { effective_value: '人工收款人' }, purpose: { working_value: null } } }),
    doc(3, 'PAYMENT_INSTRUCTION', { purpose: '采购商品全文'.repeat(100) }),
  ])} />)
  expect(screen.getByText(/本次提款：币种未识别 850.00/)).toBeTruthy()
  expect(screen.getByText(/第1笔支付：付款人未识别 → 人工收款人，USD 1.25，用途未提供/)).toBeTruthy()
  expect(screen.getByText(/第2笔支付：.*用途详见指令/)).toBeTruthy()
  expect(screen.queryByText(/采购商品全文|旧收款人|旧用途|旧金额|旧任务金额/)).toBeNull()
})

it('preserves decimals in short purpose facts and uses cached parsing without requiring review completion', () => {
  render(<CaseBusinessIntro detail={detail([doc(1, 'PAYMENT_INSTRUCTION', {
    purpose: '支付USD 1.25服务费', _parsing_current: { fields: {
      currency: { final_value: 'USD' }, amount: { machine: { value: '1.25' } },
    } },
  })])} />)
  expect(screen.getByText(/第1笔支付：.*USD 1.25，用于支付USD 1.25服务费。/)).toBeTruthy()
})

it('states missing materials and leaves a missing task empty', () => {
  const view = render(<CaseBusinessIntro detail={detail([])} />)
  expect(screen.getByText(/尚无提款指令事实/)).toBeTruthy()
  expect(screen.getByText('支付指令未提供。')).toBeTruthy()
  view.rerender(<CaseBusinessIntro detail={null} />)
  expect(screen.queryByRole('region')).toBeNull()
})
