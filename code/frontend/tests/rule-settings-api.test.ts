import { beforeEach, describe, expect, it, vi } from 'vitest'
import { http } from '@/api'
import { ruleSettingsApi, type RuleEdit } from '@/views/settings/ruleSettingsApi'

vi.mock('@/api', () => ({ http: { get: vi.fn(), post: vi.fn() } }))

describe('rule settings API transport', () => {
  beforeEach(() => vi.resetAllMocks())
  it('uses persistent version endpoints and forwards the expected version unchanged', async () => {
    vi.mocked(http.get).mockResolvedValue({ data: { items: [] } })
    vi.mocked(http.post).mockResolvedValue({ data: { rule_id: 'R17S01', version: 2 } })
    await ruleSettingsApi.list()
    await ruleSettingsApi.fields()
    await ruleSettingsApi.get('R17S01')
    await ruleSettingsApi.history('R17S01')
    await ruleSettingsApi.version('R17S01', 1)
    const body: RuleEdit = { expected_version: 1, description: 'Material comparison',
      ai_prompt: 'Inspect authorized facts', dependencies: [
        { document_type: 'DRAWDOWN_INSTRUCTION', field_key: 'amount' }],
      importance: 'high', enabled: false, reason: '' }
    const saved = await ruleSettingsApi.save('R17S01', body)
    expect(vi.mocked(http.get).mock.calls.map(call => call[0])).toEqual([
      '/api/settings/rules', '/api/settings/rules/fields', '/api/settings/rules/R17S01',
      '/api/settings/rules/R17S01/versions', '/api/settings/rules/R17S01/versions/1',
    ])
    expect(http.post).toHaveBeenCalledExactlyOnceWith('/api/settings/rules/R17S01/versions', body)
    expect(saved.version).toBe(2)
  })
  it('propagates a failed save without creating a local successful version', async () => {
    const failure = new Error('Version conflict')
    vi.mocked(http.post).mockRejectedValue(failure)
    await expect(ruleSettingsApi.save('R17S01', {} as RuleEdit)).rejects.toBe(failure)
    expect(http.get).not.toHaveBeenCalled()
  })
})
