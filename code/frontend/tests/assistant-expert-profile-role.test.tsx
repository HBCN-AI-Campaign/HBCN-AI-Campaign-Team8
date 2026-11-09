import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { CollaborationPanel } from '@/assistant/CollaborationPanel'
import { collaborationApi } from '@/assistant/collaboration'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/assistant/collaboration', () => ({ collaborationApi: { experts: vi.fn(), myProfile: vi.fn() } }))

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(collaborationApi.experts).mockResolvedValue([])
  vi.mocked(collaborationApi.myProfile).mockResolvedValue({ specialty: '', bio: '', tags: [] })
})

function mount(role: 'operator' | 'reviewer') {
  useAuthStore.getState().setAuth('test-jwt', role, '测试用户')
  render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <CollaborationPanel open onClose={() => undefined} onChanged={async () => undefined} context="" session={undefined} showShowcase={false} />
  </App></ConfigProvider>)
}

describe('expert profile permissions', () => {
  it('lets operators browse experts without exposing their unavailable profile action', async () => {
    mount('operator')
    await waitFor(() => expect(collaborationApi.experts).toHaveBeenCalled())
    expect(screen.getByRole('searchbox', { name: '搜索专家' })).toBeTruthy()
    expect(screen.queryByText('我的资料')).toBeNull()
    expect(collaborationApi.myProfile).not.toHaveBeenCalled()
  })

  it('keeps the reviewer profile editor available', async () => {
    mount('reviewer')
    fireEvent.click(screen.getByText('我的资料').closest('button')!)
    await waitFor(() => expect(collaborationApi.myProfile).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('我的专业资料')).toBeTruthy()
  })
})
