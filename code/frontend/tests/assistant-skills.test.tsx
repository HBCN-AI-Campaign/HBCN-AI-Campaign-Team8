import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { SkillPanel } from '@/assistant/SkillPanel'
import { collaborationApi } from '@/assistant/collaboration'
import type { LibrarySkill, SkillDetail } from '@/assistant/collaboration'

vi.mock('@/assistant/collaboration', async (original) => {
  const module = await original<typeof import('@/assistant/collaboration')>()
  return { ...module, collaborationApi: { library: vi.fn(), skill: vi.fn(), createSkill: vi.fn(), updateSkill: vi.fn(), deleteSkill: vi.fn(), exportSkill: vi.fn(), installSkill: vi.fn(), uninstallSkill: vi.fn() } }
})
const personal: SkillDetail = { id: 'personal-example', name: '我的币种核对', desc: '交叉检查币种差异', instructions: '读取材料、列出差异、交由有权人员确认。', version: '1.0.0', owner: '审核员', license: 'Internal', permissions: [], source_type: 'personal', can_edit: true, revision: 1 }
const builtin: LibrarySkill = { id: 'bill-check', name: '提单核对', desc: '梳理提单字段', version: '1.0.0', owner: '团队', license: 'Internal', permissions: [], source: '项目目录', installed: false, update_available: false, can_edit: false }
const mine: LibrarySkill = { ...personal, source: '本人维护', installed: true, update_available: false }

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(collaborationApi.library).mockResolvedValue([builtin, mine])
  vi.mocked(collaborationApi.skill).mockImplementation(async (id) => id === personal.id ? personal : { ...builtin, instructions: '读取提单，定位字段。' })
  vi.mocked(collaborationApi.createSkill).mockImplementation(async (body) => ({ ...personal, ...body }))
  vi.mocked(collaborationApi.updateSkill).mockImplementation(async (_id, body) => ({ ...personal, ...body, revision: 2 }))
  vi.mocked(collaborationApi.deleteSkill).mockResolvedValue({ deleted: true })
  vi.mocked(collaborationApi.exportSkill).mockResolvedValue({ filename: 'SKILL.md', content: '---\nname: personal-example\n---\n指引' })
  vi.mocked(collaborationApi.installSkill).mockResolvedValue({ installed: true })
  vi.mocked(collaborationApi.uninstallSkill).mockResolvedValue({ installed: false })
})
function mount() {
  const onSelect = vi.fn(), onChanged = vi.fn().mockResolvedValue(undefined), onClose = vi.fn()
  const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App><SkillPanel open onClose={onClose} selectedId={undefined} taskCode="TASK-1" disabled={false} onSelect={onSelect} onChanged={onChanged} /></App></ConfigProvider>)
  return { ...view, onSelect, onChanged, onClose }
}
async function openPersonal() {
  fireEvent.click(await screen.findByRole('button', { name: '查看 我的币种核对' }))
  return findDialog('我的币种核对')
}
// rc-util deliberately returns the same title ID in NODE_ENV=test. Locate the
// rendered title within its actual dialog, retaining real Ant Design components.
async function findDialog(title: string) {
  return waitFor(() => {
    const dialog = screen.getAllByRole('dialog').find((node) =>
      node.querySelector('.ant-modal-title, .ant-modal-confirm-title')?.textContent === title)
    if (!dialog) throw new Error(`Dialog not open: ${title}`)
    return dialog
  })
}
async function fill() {
  fireEvent.change(await screen.findByLabelText('技能名称'), { target: { value: '自定义核对' } })
  fireEvent.change(screen.getByLabelText('用途说明'), { target: { value: '检查提款金额' } })
  fireEvent.change(screen.getByLabelText('执行指引'), { target: { value: '先看依据，输出差异和复核点。' } })
}

describe('Skill store core user journeys', () => {
  it('S01 searches, filters mine and builtins, and shows empty results', async () => {
    mount()
    await screen.findByRole('button', { name: '查看 提单核对' })
    fireEvent.click(screen.getByText('我创建的'))
    expect(screen.queryByRole('button', { name: '查看 提单核对' })).toBeNull()
    expect(screen.getByRole('button', { name: '查看 我的币种核对' })).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索技能' }), { target: { value: '无匹配' } })
    expect(screen.getByText('没有匹配技能，试试其他关键词')).toBeTruthy()
  })

  it('S02 validates, creates, refreshes the catalog and previews the saved skill', async () => {
    const mounted = mount()
    fireEvent.click(await screen.findByRole('button', { name: '新建技能' }))
    await screen.findByLabelText('技能名称')
    await act(async () => { fireEvent.click(screen.getByText('保存技能').closest('button')!) })
    await screen.findByText('请输入技能名称', {}, { timeout: 10000 })
    expect(collaborationApi.createSkill).not.toHaveBeenCalled()
    await fill()
    fireEvent.click(screen.getByText('保存技能').closest('button')!)
    await waitFor(() => expect(collaborationApi.createSkill).toHaveBeenCalledWith({ name: '自定义核对', desc: '检查提款金额', instructions: '先看依据，输出差异和复核点。' }))
    await waitFor(() => expect(mounted.onChanged).toHaveBeenCalled())
    expect(await findDialog('自定义核对')).toBeTruthy()
    expect(mounted.onSelect).not.toHaveBeenCalled()
  })

  it('S03/S12 edits with revision, keeps unsaved text after failure, then retries', async () => {
    mount()
    const dialog = await openPersonal()
    fireEvent.click(within(dialog).getByRole('button', { name: /编辑技能/ }))
    await fill()
    vi.mocked(collaborationApi.updateSkill).mockRejectedValueOnce(new Error('技能已被更新，请重新打开详情后再编辑'))
    fireEvent.click(screen.getByText('保存技能').closest('button')!)
    await screen.findAllByText('技能已被更新，请重新打开详情后再编辑')
    expect((screen.getByRole('textbox', { name: '执行指引' }) as HTMLTextAreaElement).value).toBe('先看依据，输出差异和复核点。')
    fireEvent.click(screen.getByText('保存技能').closest('button')!)
    await waitFor(() => expect(collaborationApi.updateSkill).toHaveBeenLastCalledWith(personal.id, { name: '自定义核对', desc: '检查提款金额', instructions: '先看依据，输出差异和复核点。', revision: 1 }))
    await findDialog('自定义核对')
  })

  it('S05/S06 builtin details are readonly and selecting only notifies the composer', async () => {
    const mounted = mount()
    fireEvent.click(await screen.findByRole('button', { name: '查看 提单核对' }))
    const dialog = await findDialog('提单核对')
    expect(within(dialog).getByText('读取提单，定位字段。')).toBeTruthy()
    expect(within(dialog).queryByRole('button', { name: /编辑技能/ })).toBeNull()
    expect(within(dialog).queryByRole('button', { name: '删除技能' })).toBeNull()
    fireEvent.click(within(dialog).getByRole('button', { name: '使用此技能' }))
    expect(mounted.onSelect).toHaveBeenCalledWith(builtin.id)
    expect(mounted.onClose).toHaveBeenCalled()
  })

  it('S10 bookmarks and exports a copyable standards-based text', async () => {
    mount()
    fireEvent.click(await screen.findByRole('button', { name: '收藏 提单核对' }))
    await waitFor(() => expect(collaborationApi.installSkill).toHaveBeenCalledWith(builtin.id))
    const dialog = await openPersonal()
    fireEvent.click(within(dialog).getByRole('button', { name: '导出 SKILL.md' }))
    expect(await screen.findByText(/name: personal-example/)).toBeTruthy()
  })

  it('S11 cancels deletion without mutation, then confirms and refreshes', async () => {
    const mounted = mount()
    const dialog = await openPersonal()
    fireEvent.click(within(dialog).getByRole('button', { name: '删除技能' }))
    let confirmation = await findDialog('删除技能「我的币种核对」？')
    fireEvent.click(within(confirmation).getByRole('button', { name: /取\s*消/ }))
    expect(collaborationApi.deleteSkill).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: '删除技能' }))
    confirmation = await findDialog('删除技能「我的币种核对」？')
    fireEvent.click(within(confirmation).getByRole('button', { name: '确认删除技能' }))
    await waitFor(() => expect(collaborationApi.deleteSkill).toHaveBeenCalledWith(personal.id, 1))
    await waitFor(() => expect(mounted.onChanged).toHaveBeenCalled())
  })

  it('S12 reports loading failure and offers retry', async () => {
    vi.mocked(collaborationApi.library).mockRejectedValueOnce(new Error('目录不可达'))
    mount()
    await screen.findAllByText('目录不可达')
    fireEvent.click(screen.getAllByRole('button', { name: '重新加载' })[0])
    expect(await screen.findByRole('button', { name: '查看 提单核对' })).toBeTruthy()
  })

  it('S13 admits only one pending save and protects the submitted form', async () => {
    let finish!: (value: SkillDetail) => void
    vi.mocked(collaborationApi.createSkill).mockImplementation(() => new Promise((resolve) => { finish = resolve }))
    mount()
    fireEvent.click(await screen.findByRole('button', { name: '新建技能' }))
    await fill()
    const editor = await findDialog('新建个人技能')
    const input = screen.getByLabelText('技能名称') as HTMLInputElement
    const form = input.closest('form')!
    await act(async () => { fireEvent.submit(form); fireEvent.submit(form) })
    await waitFor(() => expect(collaborationApi.createSkill).toHaveBeenCalledTimes(1))
    await act(async () => { fireEvent.submit(form) })
    expect(collaborationApi.createSkill).toHaveBeenCalledTimes(1)
    expect(input.disabled).toBe(true)
    const cancel = within(editor).getByRole('button', { name: /取\s*消/ }) as HTMLButtonElement
    expect(cancel.disabled).toBe(true)
    fireEvent.click(cancel)
    expect(editor.getAttribute('aria-modal')).toBe('true')
    await act(async () => { finish({ ...personal, name: '自定义核对' }) })
    await findDialog('自定义核对')
    expect(collaborationApi.createSkill).toHaveBeenCalledTimes(1)
  })

  it.each(['new', 'edit'])('S14 clears an old export before %s skill content is saved', async (action) => {
    mount()
    const original = await openPersonal()
    fireEvent.click(within(original).getByRole('button', { name: '导出 SKILL.md' }))
    await screen.findByText(/name: personal-example/)
    if (action === 'new') {
      fireEvent.click(original.querySelector('.ant-modal-close')!)
      fireEvent.click(screen.getByLabelText('新建技能'))
    } else {
      fireEvent.click(within(original).getByRole('button', { name: /编辑技能/ }))
    }
    await fill()
    fireEvent.click(screen.getByText('保存技能').closest('button')!)
    const saved = await findDialog('自定义核对')
    expect(within(saved).queryByText(/name: personal-example/)).toBeNull()
  })

  it('ignores a late detail response after the panel was closed', async () => {
    let finish!: (value: SkillDetail) => void
    vi.mocked(collaborationApi.skill).mockImplementation(() => new Promise((resolve) => { finish = resolve }))
    const mounted = mount()
    fireEvent.click(await screen.findByRole('button', { name: '查看 我的币种核对' }))
    mounted.unmount()
    await act(async () => { finish(personal) })
    expect(screen.queryByRole('dialog', { name: '我的币种核对' })).toBeNull()
  })
})
