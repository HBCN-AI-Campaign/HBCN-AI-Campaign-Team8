import { beforeEach, expect, it, vi } from 'vitest'
import { http } from '@/api'
import { reviewConfigApi } from '@/review-config/api'
import { ruleSettingsApi } from '@/views/settings/ruleSettingsApi'

vi.mock('@/api', () => ({ http: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn() } }))
vi.mock('@/assistant/ragApi', () => ({ ragApi: {} }))
beforeEach(() => { vi.resetAllMocks(); vi.mocked(http.get).mockResolvedValue({ data: { items: [] } }); vi.mocked(http.post).mockResolvedValue({ data: {} }) })

it('filters both rules and field definitions by the selected set', async () => {
  await ruleSettingsApi.list('guarantee_personal')
  await ruleSettingsApi.fields('guarantee_personal')
  expect(http.get).toHaveBeenNthCalledWith(1, '/api/settings/rules', { params: { rule_set_id: 'guarantee_personal' } })
  expect(http.get).toHaveBeenNthCalledWith(2, '/api/settings/rules/fields', { params: { rule_set_id: 'guarantee_personal' } })
})
it('forwards only the requested switch patch and propagates failed saving', async () => {
  vi.mocked(http.patch).mockRejectedValue(new Error('rejected'))
  await expect(reviewConfigApi.save('case /1', { assistant_fill_enabled: true })).rejects.toThrow('rejected')
  expect(http.patch).toHaveBeenCalledWith('/api/tasks/case%20%2F1/review-config', { assistant_fill_enabled: true })
})
it('imports the actual team9 configuration without client-side success data', async () => {
  vi.mocked(http.post).mockResolvedValue({ data: { items: [], imported_rule_count: 91 } })
  expect((await reviewConfigApi.importTeam9()).imported_rule_count).toBe(91)
  expect(http.post).toHaveBeenCalledWith('/api/settings/rule-sets/import-team9', {})
})
