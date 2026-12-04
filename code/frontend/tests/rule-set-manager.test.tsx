import { App } from 'antd'
import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import RuleSetManager from '@/review-config/RuleSetManager'
import { reviewConfigApi } from '@/review-config/api'

vi.mock('@/review-config/api', () => ({ reviewConfigApi: { ruleSets: vi.fn(), createSet: vi.fn(), createRule: vi.fn(), importTeam9: vi.fn() } }))
const set = { id: 'guarantee_personal', name: '个人担保', enabled: true, business_stage: 'pre_loan', version: 1, definition: {} }
beforeEach(() => { vi.resetAllMocks(); vi.mocked(reviewConfigApi.ruleSets).mockResolvedValue({ items: [set], can_edit: true }) })

it('creates a rule in the selected set and refreshes only after persistence', async () => {
  vi.mocked(reviewConfigApi.createRule).mockResolvedValue({ rule_id: 'TEST_RULE' } as never)
  const updated = vi.fn()
  render(<App><RuleSetManager selected={set.id} onSelect={vi.fn()} onUpdated={updated} canEdit /></App>)
  const button = screen.getByRole('button', { name: '新增规则', exact: true })
  await waitFor(() => expect(button.hasAttribute('disabled')).toBe(false))
  fireEvent.click(button)
  fireEvent.change(screen.getByLabelText('规则编号'), { target: { value: 'TEST_RULE' } })
  fireEvent.change(screen.getByLabelText('规则名称'), { target: { value: '核对保证人' } })
  fireEvent.change(screen.getByLabelText('检查说明'), { target: { value: '按本案材料核对' } })
  fireEvent.change(screen.getByLabelText('AI审核要求'), { target: { value: '引用对应原件' } })
  fireEvent.click(screen.getByRole('button', { name: '保 存' }))
  await waitFor(() => expect(reviewConfigApi.createRule).toHaveBeenCalledWith(expect.objectContaining({
    rule_id: 'TEST_RULE', rule_set_id: set.id, title: '核对保证人', enabled: true,
  })))
  await waitFor(() => expect(updated).toHaveBeenCalled())
})

it('does not report or refresh an import rejected by the backend', async () => {
  vi.mocked(reviewConfigApi.importTeam9).mockRejectedValue(new Error('导入被拒绝'))
  const updated = vi.fn()
  render(<App><RuleSetManager onSelect={vi.fn()} onUpdated={updated} canEdit /></App>)
  fireEvent.click(screen.getByRole('button', { name: '导入第9组规则' }))
  await screen.findByText('导入被拒绝')
  expect(updated).not.toHaveBeenCalled()
  expect(screen.queryByText(/已导入担保规则/)).toBeNull()
})

it('hides write actions from a read-only rule viewer', async () => {
  render(<App><RuleSetManager onSelect={vi.fn()} onUpdated={vi.fn()} canEdit={false} /></App>)
  await waitFor(() => expect(reviewConfigApi.ruleSets).toHaveBeenCalled())
  expect(screen.queryByRole('button', { name: '新增规则' })).toBeNull()
  expect(screen.queryByRole('button', { name: '导入第9组规则' })).toBeNull()
})

it('selects a created set without invoking a stale previous-set refresh', async () => {
  vi.mocked(reviewConfigApi.createSet).mockResolvedValue({ ...set, id: 'custom_review', name: '自定义审核' })
  const selected = vi.fn(), updated = vi.fn()
  render(<App><RuleSetManager selected={set.id} onSelect={selected} onUpdated={updated} canEdit /></App>)
  fireEvent.click(screen.getByRole('button', { name: '新增规则集' }))
  fireEvent.change(screen.getByLabelText('规则集名称'), { target: { value: '自定义审核' } })
  fireEvent.change(screen.getByLabelText('规则集标识'), { target: { value: 'custom_review' } })
  fireEvent.click(screen.getByRole('button', { name: '保 存' }))
  await waitFor(() => expect(selected).toHaveBeenCalledWith('custom_review'))
  await waitFor(() => expect(screen.queryByLabelText('规则集名称')).toBeNull())
  expect(updated).not.toHaveBeenCalled()
})
