import { act, cleanup, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import { KnowledgeSource } from '@/assistant/KnowledgeLibrary'
import { ragApi, type RagContent, type RagDocument } from '@/assistant/ragApi'
import { useKnowledgeDocuments } from '@/assistant/useKnowledgeDocuments'

// Isolate user-visible async ordering; no network, original files, OCR or model calls.
vi.mock('@/assistant/KnowledgePdfPreview', () => ({ KnowledgePdfPreview: ({ url }: { url: string }) => <div title="原件预览">{url}</div> }))
vi.mock('@/assistant/ragApi', async original => ({ ...await original<typeof import('@/assistant/ragApi')>(), ragApi: {
  documents: vi.fn(), upload: vi.fn(), retry: vi.fn(), readLocator: vi.fn(), sourceLocator: vi.fn(),
} }))
vi.mock('antd', async () => {
  const React = await import('react')
  const components = {
    Modal: ({ children, title }: any) => React.createElement('div', { role: 'dialog' }, title, children),
    Alert: ({ message, action }: any) => React.createElement('div', { role: 'alert' }, message, action),
    Button: ({ children, onClick }: any) => React.createElement('button', { onClick }, children),
    Empty: ({ description }: any) => React.createElement('div', {}, description),
    Drawer: () => null, Input: {}, List: {}, Select: () => null, Space: () => null, Tag: () => null, Timeline: () => null, Upload: {},
  }
  return { ...components, default: components }
})

const first: RagDocument = { id: 'file-a', name: 'A.txt', scope: 'business_rules', state: 'queued', sha256: 'ab'.repeat(32) }
const second: RagDocument = { id: 'file-b', name: 'B.txt', scope: 'law', state: 'ready', retrievable: true, sha256: 'cd'.repeat(32) }
const file = { name: 'A.txt', arrayBuffer: async () => new Uint8Array([1]).buffer } as File
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}
async function settle() { await act(async () => {}) }

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.getState().setAuth('qa15-isolated-token', 'reviewer', '隔离测试')
  vi.stubGlobal('crypto', { subtle: { digest: vi.fn().mockResolvedValue(new Uint8Array(32).fill(0xab).buffer) } })
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:current-file') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
  vi.mocked(ragApi.documents).mockResolvedValue([])
})
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('QA15 new async counterexamples (isolated)', () => {
  it('does not let an earlier directory response erase the accepted upload receipt', async () => {
    const oldDirectory = deferred<RagDocument[]>()
    vi.mocked(ragApi.documents).mockReturnValueOnce(oldDirectory.promise).mockResolvedValue([first])
    vi.mocked(ragApi.upload).mockResolvedValue({ document: first, created: true })
    const { result } = renderHook(() => useKnowledgeDocuments(true))
    const oldSignal = vi.mocked(ragApi.documents).mock.calls[0][0]
    await act(async () => { await result.current.upload(file, 'business_rules') })
    expect(oldSignal?.aborted).toBe(true)
    await act(async () => { oldDirectory.resolve([]) })
    expect(result.current.docs).toEqual([first])
    expect(result.current.selected).toBe(first.id)
    expect(result.current.uploadNotice?.kind).toBe('accepted')
    expect(result.current.loading).toBe(false)
  })

  it('keeps B selected when an earlier retry for A returns after selecting B', async () => {
    const retried = deferred<{ document: RagDocument }>()
    vi.mocked(ragApi.documents).mockResolvedValue([first, second])
    vi.mocked(ragApi.retry).mockReturnValue(retried.promise)
    const { result } = renderHook(() => useKnowledgeDocuments(true))
    await settle()
    let operation!: Promise<void>
    await act(async () => {
      result.current.setSelected(first.id)
      operation = result.current.mutate(() => ragApi.retry(first.id))
    })
    act(() => result.current.setSelected(second.id))
    await act(async () => { retried.resolve({ document: first }); await operation })
    expect(result.current.selected).toBe(second.id)
    expect(result.current.docs.find(item => item.id === second.id)).toEqual(second)
    expect(ragApi.retry).toHaveBeenCalledExactlyOnceWith(first.id)
    expect(result.current.busy).toBe(false)
  })

  it('keeps B original and content when both earlier A reads arrive late', async () => {
    const oldText = deferred<RagContent>(), oldOriginal = deferred<Blob>()
    vi.mocked(ragApi.readLocator).mockReturnValueOnce(oldText.promise).mockResolvedValue({ pages: [{ page: 1, text: 'B 的解析文字' }] })
    vi.mocked(ragApi.sourceLocator).mockReturnValueOnce(oldOriginal.promise).mockResolvedValue(new Blob(['B'], { type: 'application/pdf' }))
    const view = render(<KnowledgeSource source={{ document_id: 'file-a', document_name: 'A.pdf' }} onClose={() => {}} />)
    const textSignal = vi.mocked(ragApi.readLocator).mock.calls[0][1]
    const originalSignal = vi.mocked(ragApi.sourceLocator).mock.calls[0][1]
    view.rerender(<KnowledgeSource source={{ document_id: 'file-b', document_name: 'B.pdf' }} onClose={() => {}} />)
    await settle()
    await act(async () => {
      oldText.resolve({ pages: [{ page: 1, text: 'A 的旧文字' }] })
      oldOriginal.resolve(new Blob(['A'], { type: 'application/pdf' }))
    })
    expect(textSignal?.aborted).toBe(true)
    expect(originalSignal?.aborted).toBe(true)
    expect(screen.getByText('B 的解析文字')).toBeTruthy()
    expect(screen.queryByText('A 的旧文字')).toBeNull()
    expect(screen.getByRole('link', { name: '下载原件' }).getAttribute('download')).toBe('B.pdf')
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1)
    view.unmount()
    expect(URL.revokeObjectURL).toHaveBeenCalledExactlyOnceWith('blob:current-file')
  })
})
