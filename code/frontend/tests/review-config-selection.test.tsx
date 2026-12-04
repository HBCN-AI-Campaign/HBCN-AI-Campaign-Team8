import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import RuleSetSelector from '@/review-config/RuleSetSelector'
import { reviewConfigApi } from '@/review-config/api'
import { DocumentTypeChoices } from '@/parsing/DocumentTypeChoices'
import { isGuaranteeSet } from '@/review-config/types'

vi.mock('@/review-config/api', () => ({ reviewConfigApi: { ruleSets: vi.fn() } }))

it('uses server review kind and only the two exact legacy identifiers as fallback', () => {
  expect(isGuaranteeSet('guarantee_custom', 'general')).toBe(false)
  expect(isGuaranteeSet('custom_review', 'guarantee')).toBe(true)
  expect(isGuaranteeSet('guarantee_personal', 'general')).toBe(false)
  expect(isGuaranteeSet('guarantee_custom')).toBe(false)
  expect(isGuaranteeSet('guarantee_corporate')).toBe(true)
  expect(isGuaranteeSet('guarantee_personal')).toBe(true)
  expect(isGuaranteeSet('post_loan')).toBe(false)
})

it('shows a failed catalogue read without inventing available business choices', async () => {
  vi.mocked(reviewConfigApi.ruleSets).mockRejectedValue(new Error('目录不可用'))
  render(<RuleSetSelector value="disbursement" onChange={vi.fn()} />)
  await screen.findByText('目录不可用')
  expect(screen.queryByText('放款文件审核')).toBeNull()
  expect(screen.getByRole('combobox', { name: '审核业务类别' }).hasAttribute('disabled')).toBe(true)
})

it('uses the selected configuration document vocabulary instead of the payment vocabulary', async () => {
  render(<DocumentTypeChoices files={[new File(['synthetic'], '担保.pdf')]} choices={new Map()} onChange={vi.fn()}
    types={[{ code: 'GUARANTEE', label: '保证书' }]} />)
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '第1份文件类别' }))
  await screen.findAllByText('保证书')
  expect(screen.queryByText('支付指令（境外汇款申请书）')).toBeNull()
})

it('retains the existing payment vocabulary when no configuration vocabulary is provided', async () => {
  render(<DocumentTypeChoices files={[new File(['synthetic'], 'payment.pdf')]} choices={new Map()} onChange={vi.fn()} />)
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '第1份文件类别' }))
  await screen.findAllByText('提款指令')
})
