import { beforeEach, describe, expect, it, vi } from 'vitest'
import { http } from '@/api'
import { ruleSettingsApi, type RuleEdit } from '@/views/settings/ruleSettingsApi'
import { ragApi } from '@/assistant/ragApi'

vi.mock('@/api', () => ({ http: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }))
vi.mock('@/assistant/ragApi', () => ({ ragApi: { documents: vi.fn() } }))

describe('rule settings API transport', () => {
  beforeEach(() => vi.resetAllMocks())
  it('keeps same-UUID personal and shared documents distinct and supports an empty personal library', async () => {
    const shared = {document_id:'same-id',content_sha256:'a'.repeat(64),title:'公共资料',status:'published'}
    vi.mocked(http.get).mockResolvedValue({data:{documents:[shared]}})
    vi.mocked(ragApi.documents).mockResolvedValue([{id:'same-id',name:'本人资料',sha256:'b'.repeat(64),retrievable:true}])
    expect(await ruleSettingsApi.sharedDocuments()).toEqual([
      {...shared,library:'shared'}, expect.objectContaining({document_id:'same-id',library:'personal',content_sha256:'b'.repeat(64)}),
    ])
    vi.mocked(ragApi.documents).mockResolvedValue([])
    expect(await ruleSettingsApi.sharedDocuments()).toEqual([{...shared,library:'shared'}])
  })
  it('deletes a rule with the exact expected version',async()=>{
    await ruleSettingsApi.delete('R17S01',3)
    expect(http.delete).toHaveBeenCalledExactlyOnceWith('/api/settings/rules/R17S01',{params:{expected_version:3}})
  })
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
