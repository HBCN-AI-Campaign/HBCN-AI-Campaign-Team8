import {act, fireEvent, render, screen, waitFor} from '@testing-library/react'
import {App, ConfigProvider} from 'antd'
import {MemoryRouter} from 'react-router-dom'
import {beforeEach, afterEach, expect, it, vi} from 'vitest'
import AssistantView from '@/views/AssistantView'
import {assistantApi} from '@/assistant/api'
import {collaborationApi} from '@/assistant/collaboration'
import {useAuthStore} from '@/stores/auth'

vi.mock('@/assistant/api', () => ({assistantApi: {
  sessions: vi.fn(), capabilities: vi.fn(), tasks: vi.fn(), skills: vi.fn(),
  session: vi.fn(), createSession: vi.fn(), deleteSession: vi.fn(),
}}))
vi.mock('@/assistant/collaboration', async original => ({
  ...await original<typeof import('@/assistant/collaboration')>(),
  collaborationApi: {streamMessage: vi.fn()},
}))
vi.mock('@/assistant/CollaborationPanel', () => ({CollaborationPanel: () => null}))
vi.mock('@/assistant/SkillLibraryDrawer', () => ({SkillLibraryDrawer: () => null}))
vi.mock('@/assistant/KnowledgeLibrary', () => ({KnowledgeLibrary: () => null, KnowledgeSource: () => null}))
vi.mock('@/assistant/MemberPresence', () => ({MemberPresence: () => null}))
vi.mock('@/components/PdfSourceViewer', () => ({default: () => null}))

const room = (id: number) => ({id, title: `会话${id}`, messages: [], message_count: 0, updated_at: '', task_code: null})
const pending = new Map<number, (response: Response) => void>()
const fetcher = vi.fn()
beforeEach(() => {
  vi.resetAllMocks(); pending.clear(); vi.stubGlobal('fetch', fetcher)
  useAuthStore.getState().setAuth('test-only', 'reviewer', '审核人')
  vi.mocked(assistantApi.sessions).mockResolvedValue([room(7), room(9)])
  vi.mocked(assistantApi.session).mockImplementation(async id => room(id))
  vi.mocked(assistantApi.createSession).mockResolvedValue(room(7))
  vi.mocked(assistantApi.capabilities).mockResolvedValue({configured: true} as never)
  vi.mocked(assistantApi.tasks).mockResolvedValue([])
  vi.mocked(assistantApi.skills).mockResolvedValue([])
  vi.mocked(collaborationApi.streamMessage).mockImplementation(async function* () {
    yield {event: 'message_end', message: {id: 3, role: 'assistant', content: 'B回答', status: 'completed', steps: [], citations: []}}
  })
  fetcher.mockImplementation((url: string, options?: RequestInit) => {
    if (options?.method === 'POST') {
      const id = Number(url.match(/sessions\/(\d+)\/files/)![1])
      return new Promise<Response>(resolve => pending.set(id, resolve))
    }
    return Promise.resolve(Response.json([]))
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(url = '/assistant?session_id=7') {
  return render(<ConfigProvider theme={{token: {motion: false}}}><App>
    <MemoryRouter initialEntries={[url]} future={{v7_startTransition: true, v7_relativeSplatPath: true}}><AssistantView/></MemoryRouter>
  </App></ConfigProvider>)
}
const editor = () => screen.getByPlaceholderText('输入问题，或粘贴需要翻译、总结、起草的内容…') as HTMLTextAreaElement
async function switchTo(id: number) {
  fireEvent.click(screen.getAllByText(`会话${id}`)[0])
  await waitFor(() => expect(screen.getAllByText(`会话${id}`).length).toBeGreaterThan(1))
}
async function upload(view: ReturnType<typeof mount>, id: number) {
  const button = await screen.findByRole('button', {name: /上传附件/}) as HTMLButtonElement
  await waitFor(() => expect(button.disabled).toBe(false))
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {target: {files: [new File(['actual bytes'], `A${id}.txt`)]}})
  await waitFor(() => expect(pending.has(id)).toBe(true))
}

it('lets B edit and send while A uploads, then keeps A busy when returning', async () => {
  const view = mount()
  await waitFor(() => expect(editor().disabled).toBe(false))
  await upload(view, 7)
  expect(editor().disabled).toBe(true)
  await switchTo(9)
  expect(editor().disabled).toBe(false)
  fireEvent.change(editor(), {target: {value: 'B自己的问题'}})
  fireEvent.click(screen.getByRole('button', {name: '发送消息'}))
  await waitFor(() => expect(collaborationApi.streamMessage).toHaveBeenCalled())
  expect(vi.mocked(collaborationApi.streamMessage).mock.calls[0][0]).toBe(9)
  await waitFor(() => expect(editor().value).toBe(''))
  await switchTo(7)
  expect(editor().disabled).toBe(true)
  expect((screen.getByRole('button', {name: /上传附件/}) as HTMLButtonElement).disabled).toBe(true)
  await act(async () => { pending.get(7)!(Response.json({id: 'received-a'})) })
  await waitFor(() => expect(editor().disabled).toBe(false))
})

it('finishes A without releasing B and retains pending A across attachment remount', async () => {
  const view = mount()
  await waitFor(() => expect(editor().disabled).toBe(false))
  await upload(view, 7)
  fireEvent.click(screen.getByText('查知识库', {selector: '.ant-segmented-item-label'}))
  fireEvent.click(screen.getByText('问 AI', {selector: '.ant-segmented-item-label'}))
  expect((await screen.findByRole('button', {name: /上传附件/}) as HTMLButtonElement).disabled).toBe(true)
  await switchTo(9)
  await upload(view, 9)
  expect(editor().disabled).toBe(true)
  await act(async () => { pending.get(7)!(Response.json({id: 'received-a'})) })
  expect(editor().disabled).toBe(true)
  expect((screen.getByRole('button', {name: /上传附件/}) as HTMLButtonElement).disabled).toBe(true)
  await act(async () => { pending.get(9)!(Response.json({detail: 'B上传未接收'}, {status: 422})) })
  await waitFor(() => expect(editor().disabled).toBe(false))
  expect(await screen.findByText('B上传未接收')).toBeTruthy()
})

it('binds a new office upload to the created room and releases it after failure', async () => {
  const view = mount('/assistant')
  await waitFor(() => expect(editor().disabled).toBe(false))
  await upload(view, 7)
  expect(assistantApi.createSession).toHaveBeenCalledTimes(1)
  expect(editor().disabled).toBe(true)
  await act(async () => { pending.get(7)!(Response.json({detail: '未接收附件'}, {status: 422})) })
  await waitFor(() => expect(editor().disabled).toBe(false))
  expect(await screen.findByText('未接收附件')).toBeTruthy()
})

it('releases upload preparation when room creation fails without posting the file', async () => {
  vi.mocked(assistantApi.createSession).mockRejectedValue(new Error('建会话暂不可用'))
  const view = mount('/assistant')
  await waitFor(() => expect(editor().disabled).toBe(false))
  fireEvent.change(view.container.querySelector('input[type="file"]')!, {target: {files: [new File(['actual bytes'], 'new.txt')]}})
  expect(await screen.findByText('创建会话失败，请重试')).toBeTruthy()
  await waitFor(() => expect(editor().disabled).toBe(false))
  expect((screen.getByRole('button', {name: /上传附件/}) as HTMLButtonElement).disabled).toBe(false)
  expect(pending.size).toBe(0)
  expect(fetcher.mock.calls.some(([, options]) => options?.method==='POST')).toBe(false)
})
