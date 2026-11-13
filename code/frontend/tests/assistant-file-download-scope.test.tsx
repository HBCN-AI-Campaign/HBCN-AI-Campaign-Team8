import {useState} from 'react'
import {App, ConfigProvider} from 'antd'
import {act, fireEvent, render, screen, waitFor} from '@testing-library/react'
import {afterEach, beforeEach, expect, it, vi} from 'vitest'
import {ConversationFiles} from '@/assistant/ConversationFiles'
import {useAuthStore} from '@/stores/auth'

const fetcher = vi.fn()
const createUrl = vi.fn((_blob: Blob) => 'blob:download-result')
const revokeUrl = vi.fn()
beforeEach(() => {
  vi.stubGlobal('fetch', fetcher)
  fetcher.mockReset()
  createUrl.mockClear()
  revokeUrl.mockClear()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = createUrl
    static revokeObjectURL = revokeUrl
  })
  useAuthStore.setState({token: 'download-test-token', role: 'reviewer'})
})
afterEach(() => vi.unstubAllGlobals())

function Workspace() {
  const [session, setSession] = useState(7)
  return <ConfigProvider theme={{token: {motion: false}}}><App>
    <button onClick={() => setSession(9)}>切换会话B</button>
    <ConversationFiles sessionId={session} disabled={false} revision="0" uploading={false} onUploading={vi.fn()} ensureSession={vi.fn()}/>
  </App></ConfigProvider>
}

function setupDownload() {
  let resolve!: (response: Response) => void
  const pending = new Promise<Response>(accept => { resolve = accept })
  fetcher.mockImplementation((url: string) => {
    if (url.endsWith('/7/files/file-a')) return pending
    return Promise.resolve(Response.json(url.endsWith('/7/files')
      ? [{id: 'file-a', name: '会话A.xlsx', kind: 'input', size: 100}]
      : [{id: 'file-b', name: '会话B.xlsx', kind: 'input', size: 100}]))
  })
  return resolve
}

it('keeps a late failed download from A out of the current B attachment panel', async () => {
  const complete = setupDownload()
  render(<Workspace/>)
  fireEvent.click(await screen.findByRole('button', {name: /会话A.xlsx/}))
  fireEvent.click(screen.getByRole('button', {name: '切换会话B'}))
  expect(await screen.findByRole('button', {name: /会话B.xlsx/})).toBeTruthy()
  await act(async () => { complete(Response.json({detail: '会话A附件下载失败'}, {status: 503})) })
  expect(screen.queryByText('会话A附件下载失败')).toBeNull()
  expect(screen.getByRole('button', {name: /会话B.xlsx/})).toBeTruthy()
})

it('still shows a failed download when its session remains current', async () => {
  const complete = setupDownload()
  render(<Workspace/>)
  fireEvent.click(await screen.findByRole('button', {name: /会话A.xlsx/}))
  await act(async () => { complete(Response.json({detail: '会话A附件下载失败'}, {status: 503})) })
  expect(await screen.findByText('会话A附件下载失败')).toBeTruthy()
})

it('still downloads a successful attachment using its actual blob and filename', async () => {
  const complete = setupDownload()
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const create = document.createElement.bind(document)
  const anchor = create('a')
  vi.spyOn(document, 'createElement').mockImplementation((tag, options) => tag === 'a' ? anchor : create(tag, options))
  render(<Workspace/>)
  fireEvent.click(await screen.findByRole('button', {name: /会话A.xlsx/}))
  const actualBlob = new Blob(['actual spreadsheet bytes'])
  await act(async () => { complete({ok: true, blob: async () => actualBlob} as Response) })
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
  expect(createUrl).toHaveBeenCalledTimes(1)
  expect(createUrl).toHaveBeenCalledWith(actualBlob)
  expect(anchor.download).toBe('会话A.xlsx')
  expect(anchor.href).toBe('blob:download-result')
})

it('clears a previous download failure when the user retries and downloads successfully', async () => {
  let finish!: (response: Response) => void
  const retried = new Promise<Response>(resolve => { finish = resolve })
  let attempts = 0
  fetcher.mockImplementation((url: string) => {
    if (url.endsWith('/7/files/file-a')) {
      return ++attempts === 1 ? Promise.resolve(Response.json({detail: '本次文件暂不可用'}, {status: 503})) : retried
    }
    return Promise.resolve(Response.json([{id: 'file-a', name: '会话A.xlsx', kind: 'input', size: 100}]))
  })
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const create = document.createElement.bind(document), anchor = create('a')
  vi.spyOn(document, 'createElement').mockImplementation((tag, options) => tag === 'a' ? anchor : create(tag, options))
  render(<Workspace/>)
  fireEvent.click(await screen.findByRole('button', {name: /会话A.xlsx/}))
  expect(await screen.findByText('本次文件暂不可用')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', {name: /会话A.xlsx/}))
  expect(screen.queryByText('本次文件暂不可用')).toBeNull()
  const actualBlob = new Blob(['actual retry result'])
  await act(async () => { finish({ok: true, blob: async () => actualBlob} as Response) })
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
  expect(createUrl).toHaveBeenCalledWith(actualBlob)
  expect(anchor.download).toBe('会话A.xlsx')
  expect(screen.queryByText('本次文件暂不可用')).toBeNull()
  expect(attempts).toBe(2)
})
