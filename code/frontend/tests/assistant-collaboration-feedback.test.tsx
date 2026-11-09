import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { beforeEach, expect, it, vi } from 'vitest'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { collaborationApi } from '@/assistant/collaboration'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/assistant/collaboration', () => ({ collaborationApi: {
  experts: vi.fn(), invite: vi.fn(), myProfile: vi.fn(), profile: vi.fn(),
} }))
const expert = { user_id: 2, name: '单证专家', specialty: '国际结算', bio: '核验贸易材料', tags: ['提单'], joined: false, is_self: false, profile_source: '本人维护' }
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ role: 'reviewer' })
  vi.mocked(collaborationApi.experts).mockResolvedValue([expert])
})
function mount() {
  const changed = vi.fn().mockResolvedValue(undefined)
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><CollaborationPanel inline open onClose={() => undefined}
    onChanged={changed} context="提单" showShowcase={false}
    session={{ id: 3, title: '贸易核验', task_code: 'TASK-1', can_manage: true, message_count: 2, updated_at: '' }} /></App></ConfigProvider>)
  return changed
}
it('invitation waits for explicit sharing confirmation and refreshes joined state only after receipt', async () => {
  let complete!: (value: unknown) => void
  vi.mocked(collaborationApi.invite).mockImplementation(() => new Promise(resolve => { complete = resolve }))
  const changed = mount()
  fireEvent.click(await screen.findByRole('button', { name: /邀请加入/ }, { timeout: 10000 }))
  await screen.findByText(/对方将能阅读当前会话的完整历史/)
  expect(collaborationApi.invite).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: '确认共享并邀请' }))
  await waitFor(() => expect(collaborationApi.invite).toHaveBeenCalledWith(3, 2))
  expect(changed).not.toHaveBeenCalled()
  vi.mocked(collaborationApi.experts).mockResolvedValue([{ ...expert, joined: true }])
  await act(async () => { complete({}) })
  await screen.findByRole('button', { name: '已在会话' })
  expect(changed).toHaveBeenCalledTimes(1)
})
it('failed profile read explains failure without opening a blank editor', async () => {
  vi.mocked(collaborationApi.myProfile).mockRejectedValue(new Error('本人资料读取失败'))
  mount()
  fireEvent.click(await screen.findByRole('button', { name: /我的资料/ }))
  await waitFor(() => expect(screen.getAllByText('本人资料读取失败').length).toBeGreaterThan(0), { timeout: 10000 })
  expect(screen.queryByRole('textbox', { name: '个人介绍' })).toBeNull()
  expect(collaborationApi.profile).not.toHaveBeenCalled()
})
