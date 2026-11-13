import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '../src/api'
import { useSupplement } from '../src/views/task-object/hooks/useSupplement'
import type { SupplementDocumentInput, TaskDetail } from '../src/types'

vi.mock('../src/api', () => ({ api: { supplementTask: vi.fn(), taskDetail: vi.fn() } }))
const messages = { info: vi.fn(), success: vi.fn(), warning: vi.fn() } as unknown as MessageInstance
const incoming: SupplementDocumentInput = { doc_code: 'WAYBILL-01', type_code: 'WAYBILL',
  pdf_file: 'uploads/isolated/original.pdf', parse_run_id: 'isolated-receipt', fields: {} }

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'CASE' } as never)
  vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE', documents: [] } as unknown as TaskDetail)
})

describe('supplement versions after other saved input changes', () => {
  it('uses the newly read material version when no supplement draft existed', async () => {
    const { result, rerender } = renderHook(({ digest }) => useSupplement('CASE', vi.fn(), messages, undefined, digest),
      { initialProps: { digest: 'before-saved-field-or-delete' } })
    expect(result.current.inputDigest).toBe('before-saved-field-or-delete')
    // The page has just read the confirmed new version after a different save.
    rerender({ digest: 'after-saved-field-or-delete' })
    act(() => result.current.setSuppDocuments([incoming]))
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).toHaveBeenCalledExactlyOnceWith('CASE', expect.objectContaining({
      input_digest: 'after-saved-field-or-delete', documents: [incoming],
    }))
  })

  it.each(['field', 'file', 'parsing'] as const)('keeps the existing %s draft bound to its original version', async kind => {
    const { result, rerender } = renderHook(({ digest }) => useSupplement('CASE', vi.fn(), messages, undefined, digest),
      { initialProps: { digest: 'draft-version' } })
    act(() => {
      if (kind === 'field') result.current.setField('WAYBILL-OLD', 'amount', '123')
      else if (kind === 'file') result.current.setSuppDocuments([incoming])
      else result.current.setParsing(true)
    })
    rerender({ digest: 'externally-updated-version' })
    expect(result.current.inputDigest).toBe('draft-version')
    if (kind === 'parsing') {
      await act(async () => result.current.doSupplement())
      expect(api.supplementTask).not.toHaveBeenCalled()
    } else {
      await act(async () => result.current.doSupplement())
      expect(api.supplementTask).toHaveBeenCalledWith('CASE', expect.objectContaining({ input_digest: 'draft-version' }))
    }
  })
})
