import { App } from 'antd'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
vi.mock('@/api', () => ({ http: { get: vi.fn(), put: vi.fn() } }))
import { http } from '@/api'
import GlossarySettings from '../src/views/settings/GlossarySettings'

it('真实组件显示来源与用户说明，保存只发送可编辑字段并保留修订号', async () => {
  const term = { id: 'T006', term: '待核实', revision: 1, aliases: [], user_note: '',
    plain_explanation: '当前判断未确认', source_definition: '', authority: false,
    status: '系统工作定义建议', scope: '本站', research_version: '2026-11-02-v1', sources: [], gap_or_caution: '待业务确认' }
  vi.mocked(http.get).mockResolvedValue({ data: { contract_version: 'glossary-v1', terms: [term], can_edit: true } })
  vi.mocked(http.put).mockResolvedValue({ data: { ...term, revision: 2, user_note: '业务补充' } })
  render(<App><GlossarySettings /></App>)
  fireEvent.click(await screen.findByRole('button', { name: '待核实' }))
  expect(await screen.findByText('未取得直接定义原文')).toBeTruthy()
  expect(screen.getByText('通俗说明（编写）')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('用户说明'), { target: { value: '业务补充' } })
  fireEvent.click(screen.getByRole('button', { name: '保 存' }))
  await waitFor(() => expect(http.put).toHaveBeenCalledWith('/api/glossary/T006', {
    revision: 1, user_note: '业务补充', aliases: [],
  }))
  expect(await screen.findByText('修订 2 · 研究资料 2026-11-02-v1')).toBeTruthy()
})
