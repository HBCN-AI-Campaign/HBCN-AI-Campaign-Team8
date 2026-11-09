import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi, beforeEach } from 'vitest'
vi.mock('@/api', () => ({ http: { get: vi.fn(), put: vi.fn() } }))
import { http } from '@/api'
import GlossarySettings from '@/views/settings/GlossarySettings'

beforeEach(() => vi.resetAllMocks())

it.each(['another', 'closed', 'same'])('slow saving respects the current detail: %s', async (destination) => {
  const first = { id: 'T001', term: '授信函', revision: 1, aliases: [], user_note: '',
    plain_explanation: '合同口径', source_definition: '', authority: false,
    status: '待核实', scope: '本站', research_version: 'v1', sources: [], gap_or_caution: '' }
  const second = { ...first, id: 'T002', term: '提款', user_note: '第二个词条' }
  vi.mocked(http.get).mockResolvedValue({ data: { contract_version: 'glossary-v1', terms: [first, second], can_edit: true } })
  let complete!: (value: unknown) => void
  vi.mocked(http.put).mockImplementation(() => new Promise(resolve => { complete = resolve }))
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><GlossarySettings /></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button', { name: '授信函' }))
  fireEvent.change(screen.getByLabelText('用户说明'), { target: { value: '保存授信函的新说明' } })
  fireEvent.click(screen.getByRole('button', { name: '保 存' }))
  await waitFor(() => expect(http.put).toHaveBeenCalledTimes(1))
  if (destination !== 'same') fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  if (destination === 'another') {
    fireEvent.click(screen.getByRole('button', { name: '提款' }))
    await waitFor(() => expect((screen.getByLabelText('用户说明') as HTMLTextAreaElement).value).toBe('第二个词条'))
  }
  await act(async () => { complete({ data: { ...first, revision: 2, user_note: '保存授信函的新说明' } }) })
  expect(screen.getByRole('row', { name: /授信函 保存授信函的新说明/ })).toBeTruthy()
  if (destination === 'closed') expect(screen.queryByLabelText('用户说明')).toBeNull()
  else if (destination === 'another') expect((screen.getByLabelText('用户说明') as HTMLTextAreaElement).value).toBe('第二个词条')
  else expect(await screen.findByText('修订 2 · 研究资料 v1')).toBeTruthy()
})
