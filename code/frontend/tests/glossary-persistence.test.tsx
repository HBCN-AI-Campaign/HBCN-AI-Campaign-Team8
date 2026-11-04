import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach } from 'vitest'
vi.mock('@/api', () => ({ http: { get: vi.fn(), put: vi.fn() } }))
import { http } from '@/api'
import { listGlossary, saveGlossary, citationUrl, type GlossaryEntry } from '../src/views/settings/glossaryApi'
import { useGlossary } from '../src/views/task-object/glossary/useGlossary'
import { buildGlossaryIndex } from '../src/views/task-object/glossary/glossaryData'

const entry = { id: 'T001', term: '授信函', revision: 1, user_note: '', aliases: [],
  plain_explanation: '合同口径', source_definition: '', authority: false, sources: [],
  status: '未找到直接定义', scope: '本合同', gap_or_caution: '' } as unknown as GlossaryEntry
const response = (terms: GlossaryEntry[]) => ({ data: { contract_version: 'glossary-v1', can_edit: true, terms } })
beforeEach(() => vi.resetAllMocks())
describe('shared glossary persistence adapter', () => {
  it('saves revision and refreshes mounted consumer with the persisted response', async () => {
    vi.mocked(http.get).mockResolvedValue(response([entry]))
    const { result } = renderHook(() => useGlossary())
    await waitFor(() => expect(result.current.terms[0]?.definition).toBe('合同口径'))
    const updated = { ...entry, revision: 2, user_note: '业务修订' }
    vi.mocked(http.put).mockResolvedValue({ data: updated })
    vi.mocked(http.get).mockResolvedValue(response([updated]))
    await act(async () => { await saveGlossary(entry, '业务修订', []) })
    await waitFor(() => expect(result.current.terms[0]?.definition).toBe('业务修订'))
    expect(http.put).toHaveBeenCalledWith('/api/glossary/T001', { revision: 1, user_note: '业务修订', aliases: [] })
  })
  it('does not hide an empty table or failed service behind static content', async () => {
    vi.mocked(http.get).mockResolvedValue(response([]))
    expect((await listGlossary()).terms).toEqual([])
    vi.mocked(http.get).mockRejectedValue(new Error('offline'))
    const { result } = renderHook(() => useGlossary())
    await waitFor(() => expect(result.current.error).toBe('术语暂不可用'))
    expect(result.current.terms).toEqual([])
  })
  it('does not signal saved state after a rejected write', async () => {
    const spy = vi.fn(); window.addEventListener('glossary-changed', spy)
    vi.mocked(http.put).mockRejectedValue({ response: { status: 409 } })
    await expect(saveGlossary(entry, 'new', [])).rejects.toBeTruthy()
    expect(spy).not.toHaveBeenCalled(); window.removeEventListener('glossary-changed', spy)
  })
  it('drops ambiguous aliases and rejects script citation links', () => {
    const index = buildGlossaryIndex([
      { term: '授信（甲）', definition: '甲', aliases: ['授信'] },
      { term: '授信（乙）', definition: '乙', aliases: ['授信'] },
    ])
    expect(index.matchers.some(m => m.phrase === '授信')).toBe(false)
    expect(citationUrl('javascript:alert(1)')).toBeUndefined()
    expect(citationUrl('https://www.nfra.gov.cn/')).toBe('https://www.nfra.gov.cn/')
  })
})
