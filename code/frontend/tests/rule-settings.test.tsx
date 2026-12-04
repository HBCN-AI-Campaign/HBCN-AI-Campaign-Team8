import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RuleSettings from '@/views/settings/RuleSettings'
import { ruleSettingsApi, type RuleRevision } from '@/views/settings/ruleSettingsApi'

vi.mock('@/views/settings/ruleSettingsApi', () => ({
  ruleSettingsApi: { list: vi.fn(), fields: vi.fn(), sharedDocuments: vi.fn(), get: vi.fn(), history: vi.fn(), save: vi.fn(), delete: vi.fn() },
}))
vi.mock('@/review-config/RuleSetManager', () => ({ default: () => null }))
vi.mock('@/api', () => ({ apiErrorMessage: (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback }))

const fields = [
  { document_type: 'DRAWDOWN_INSTRUCTION', document_label: '提款指令', field_key: 'amount', field_label: '金额' },
  { document_type: 'DRAWDOWN_INSTRUCTION', document_label: '提款指令', field_key: 'currency', field_label: '币种' },
  { document_type: 'DRAWDOWN_INSTRUCTION', document_label: '提款指令', field_key: 'payment_account', field_label: '支付账号' },
]
const row: RuleRevision = {
  rule_id: 'R17S01', rule_no: 17, sub_no: 1, title: '支付金额核对', category: '提款与支付',
  description: '核对本次材料中的金额覆盖', ai_prompt: '依据授权原文独立核对，不预设答案',
  dependencies: fields.map(({ document_type, field_key }) => ({ document_type, field_key })),
  data_dependencies: [],
  dependency_note: '明确字段引用，非全部语义依赖', unresolved_references: [],
  importance: 'high', enabled: true, execution_kind: 'existing_code_then_sdk',
  deterministic_notice: '已有代码计算及原判保留',
  implementation: { file: 'app/rule_engine/rules_v2.py', class_name: 'SyntheticRule', sha256: 'a'.repeat(64), code: 'existing calculation' },
  source_mapping: { source: 'offline fixture' }, version: 1, content_hash: 'b'.repeat(64),
  audit: { actor_id: null, actor_name: '规则基线', action: 'baseline_import',
    previous_version: null, reason: '', created_at: '2026-11-03T00:00:00Z' },
}
const newer: RuleRevision = { ...row, version: 2, enabled: false, dependencies: row.dependencies.slice(0, 2),
  description: '更新后的检查说明', ai_prompt: '只检查本次明确关联的两项字段',
  content_hash: 'c'.repeat(64), audit: { ...row.audit, actor_id: 2, actor_name: '复核用户',
    action: 'new_version', previous_version: 1, reason: '调整字段', created_at: '2026-11-03T00:05:00Z' } }

function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App><RuleSettings /></App></ConfigProvider>)
}
async function openEditor() {
  fireEvent.click(await screen.findByText('编辑'))
  await screen.findByLabelText('移除字段 提款指令 / 支付账号 (payment_account)')
}

describe('settings rule maintenance', () => {
  it('deletes only after confirmation and removes the current row', async () => {
    vi.mocked(ruleSettingsApi.delete).mockResolvedValue()
    mount()
    fireEvent.click(await screen.findByRole('button', {name: '删除'}))
    expect(ruleSettingsApi.delete).not.toHaveBeenCalled()
    const confirmation = await screen.findByRole('tooltip')
    fireEvent.click(within(confirmation).getByRole('button', {name: /删\s*除/}))
    await waitFor(() => expect(ruleSettingsApi.delete).toHaveBeenCalledExactlyOnceWith(row.rule_id, 1))
    await screen.findByText(/已删除；后续审核/)
    expect(screen.queryByRole('button', {name: '编辑'})).toBeNull()
  })
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(ruleSettingsApi.list).mockResolvedValue({
      items: [row], count: 1, group_count: 1, can_edit: true, save_reexecutes_tasks: false,
    })
    vi.mocked(ruleSettingsApi.fields).mockResolvedValue(fields)
    vi.mocked(ruleSettingsApi.sharedDocuments).mockResolvedValue([{
      document_id: '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc', content_sha256: 'd'.repeat(64),
      title: '制裁名单', status: 'published',
    }])
    vi.mocked(ruleSettingsApi.get).mockResolvedValue(row)
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([row])
    vi.mocked(ruleSettingsApi.save).mockResolvedValue(newer)
  })

  it('saves three fields changed to two with explicit expected version and disabled state', async () => {
    mount()
    await openEditor()
    fireEvent.click(screen.getByText('规则说明与 AI 检查提示'))
    fireEvent.change(screen.getByLabelText('规则说明'), { target: { value: newer.description } })
    fireEvent.change(screen.getByLabelText('AI 检查提示'), { target: { value: newer.ai_prompt } })
    fireEvent.click(screen.getByLabelText('移除字段 提款指令 / 支付账号 (payment_account)'))
    fireEvent.click(screen.getByLabelText('启用这项检查'))
    fireEvent.click(screen.getByText('保存为新版本'))
    await waitFor(() => expect(ruleSettingsApi.save).toHaveBeenCalledExactlyOnceWith('R17S01', {
      expected_version: 1, description: newer.description, ai_prompt: newer.ai_prompt,
      dependencies: newer.dependencies, importance: 'high', enabled: false, reason: '',
      data_dependencies: [],
    }))
    await screen.findAllByText('R17S01 已保存 v2（已停用）；旧结果待应用规则变更。')
    expect(ruleSettingsApi.list).toHaveBeenCalledTimes(1)
    expect(screen.getByText('规则维护模块已就绪，审核版本接线待统一联调')).toBeTruthy()
    expect(screen.queryByLabelText(/移除字段.*payment_account/)).toBeNull()
  })

  it('toggles the whole check from the list through a new version, then re-enables it', async () => {
    const disabled = { ...row, enabled: false, version: 2 }
    const enabled = { ...row, enabled: true, version: 3 }
    vi.mocked(ruleSettingsApi.save).mockResolvedValueOnce(disabled).mockResolvedValueOnce(enabled)
    mount()
    fireEvent.click(await screen.findByRole('button', { name: '停用这项检查' }))
    await screen.findByRole('button', { name: '启用这项检查' })
    expect(ruleSettingsApi.save).toHaveBeenNthCalledWith(1, row.rule_id, {
      expected_version: 1, description: row.description, ai_prompt: row.ai_prompt,
      dependencies: row.dependencies, data_dependencies: [], importance: row.importance,
      enabled: false, reason: '停用这项检查',
    })
    expect(screen.getByText(/旧结果待应用规则变更/)).toBeTruthy()
    expect(screen.getByText(/保存未执行审核/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '启用这项检查' }))
    await screen.findByRole('button', { name: '停用这项检查' })
    expect(ruleSettingsApi.save).toHaveBeenNthCalledWith(2, row.rule_id, expect.objectContaining({
      expected_version: 2, enabled: true, reason: '启用这项检查',
    }))
    expect(ruleSettingsApi.get).not.toHaveBeenCalled()
  })

  it('searches by UUID and binds the automatic version without asking for purpose, SHA or dates', async () => {
    const bound = { document_id: '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc', content_sha256: 'd'.repeat(64) }
    const saved = { ...newer, data_dependencies: [bound] }
    vi.mocked(ruleSettingsApi.save).mockResolvedValue(saved)
    mount()
    await openEditor()
    fireEvent.click(screen.getByText('添加数据依赖'))
    const select = screen.getByRole('combobox', { name: '数据（本人个人库与公共库）' })
    fireEvent.mouseDown(select)
    fireEvent.change(select, { target: { value: '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc' } })
    fireEvent.click(await screen.findByText('公共 · 制裁名单'))
    expect(screen.queryByLabelText('用于检查什么')).toBeNull()
    expect(screen.queryByLabelText('适用范围或日期')).toBeNull()
    expect(screen.queryByLabelText('资料版本 SHA256')).toBeNull()
    expect(screen.getByText(/已绑定版本：dddddddddddd/)).toBeTruthy()
    expect(screen.getAllByText(bound.document_id).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByText('保存为新版本'))
    await waitFor(() => expect(ruleSettingsApi.save).toHaveBeenCalledWith('R17S01', expect.objectContaining({
      data_dependencies: [expect.objectContaining({ document_id: '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc',
        library: 'shared', content_sha256: 'd'.repeat(64) })],
    })))
    vi.mocked(ruleSettingsApi.get).mockResolvedValue(saved)
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([saved, row])
    fireEvent.click(screen.getByRole('button', { name: /关\s*闭/ }))
    fireEvent.click(screen.getByText('编辑'))
    await screen.findByRole('combobox', { name: '查看版本历史' })
    expect(screen.getAllByText(bound.document_id).length).toBeGreaterThan(0)
    expect(screen.getByText(bound.content_sha256)).toBeTruthy()
    expect(screen.getByText(/已绑定版本：dddddddddddd/)).toBeTruthy()
  })

  it('keeps a historical binding and its context unchanged when saving unrelated rule edits', async () => {
    const bound = { document_id: '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc', content_sha256: 'e'.repeat(64),
      purpose: '既有规则用途', applicability: '既有适用范围，不自动推断新日期' }
    vi.mocked(ruleSettingsApi.get).mockResolvedValue({ ...row, data_dependencies: [bound] })
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([{ ...row, data_dependencies: [bound] }])
    mount()
    await openEditor()
    expect(screen.getByText(/已绑定版本：eeeeeeeeeeee/)).toBeTruthy()
    fireEvent.click(screen.getByText('保存为新版本'))
    await waitFor(() => expect(ruleSettingsApi.save).toHaveBeenCalledWith('R17S01', expect.objectContaining({ data_dependencies: [bound] })))
  })

  it('appends both libraries without replacing a prior binding, reopens all versions and removes only one dependency', async () => {
    const id = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
    const shared = { library: 'shared' as const, document_id: id, content_sha256: 'd'.repeat(64) }
    const personal = { library: 'personal' as const, owner_id: 1, document_id: id, content_sha256: 'e'.repeat(64) }
    vi.mocked(ruleSettingsApi.sharedDocuments).mockResolvedValue([
      { ...shared, title: '公共日历', status: 'published' },
      { ...personal, title: '本人名单', status: 'published' },
    ])
    const saved = { ...row, version: 2, data_dependencies: [shared, personal] }
    vi.mocked(ruleSettingsApi.save).mockResolvedValue(saved)
    mount()
    await openEditor()
    fireEvent.click(screen.getByText('添加数据依赖'))
    fireEvent.mouseDown(screen.getAllByRole('combobox', { name: '数据（本人个人库与公共库）' })[0])
    fireEvent.click(await screen.findByText('公共 · 公共日历'))
    fireEvent.click(screen.getByText('添加数据依赖'))
    fireEvent.mouseDown(screen.getAllByRole('combobox', { name: '数据（本人个人库与公共库）' })[1])
    fireEvent.click((await screen.findAllByText('个人 · 本人名单'))
      .find(node => !node.closest('.ant-select-dropdown-hidden'))!)
    expect(screen.getByText(/已绑定版本：dddddddddddd/)).toBeTruthy()
    expect(screen.getByText(/已绑定版本：eeeeeeeeeeee/)).toBeTruthy()
    fireEvent.click(screen.getByText('保存为新版本'))
    await waitFor(() => expect(ruleSettingsApi.save).toHaveBeenCalledWith(row.rule_id, expect.objectContaining({
      data_dependencies: [expect.objectContaining(shared), expect.objectContaining({
        library: 'personal', document_id: id, content_sha256: personal.content_sha256,
      })],
    })))
    vi.mocked(ruleSettingsApi.get).mockResolvedValue(saved)
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([saved, row])
    fireEvent.click(screen.getByRole('button', { name: /关\s*闭/ }))
    fireEvent.click(screen.getByText('编辑'))
    await waitFor(() => expect(screen.getAllByRole('combobox', { name: '数据（本人个人库与公共库）' })).toHaveLength(2))
    expect(screen.getByText(shared.content_sha256)).toBeTruthy()
    expect(screen.getByText(personal.content_sha256)).toBeTruthy()
    fireEvent.click(screen.getAllByText('移除这项数据依赖')[0])
    expect(screen.queryByText(shared.content_sha256)).toBeNull()
    expect(screen.getByText(personal.content_sha256)).toBeTruthy()
    vi.mocked(ruleSettingsApi.save).mockResolvedValue({ ...saved, version: 3, data_dependencies: [personal] })
    fireEvent.click(screen.getByText('保存为新版本'))
    await waitFor(() => expect(ruleSettingsApi.save).toHaveBeenLastCalledWith(row.rule_id, expect.objectContaining({
      expected_version: 2, data_dependencies: [personal],
    })))
    expect(saved.data_dependencies).toEqual([shared, personal])
  })

  it('retains edits on a conflict and offers explicit reload without reporting success', async () => {
    vi.mocked(ruleSettingsApi.save).mockRejectedValue(new Error('规则版本冲突，请重新读取'))
    mount()
    await openEditor()
    fireEvent.click(screen.getByText('规则说明与 AI 检查提示'))
    fireEvent.change(screen.getByLabelText('规则说明'), { target: { value: '尚未保存的编辑' } })
    fireEvent.click(screen.getByText('保存为新版本'))
    await screen.findByText('规则版本冲突，请重新读取')
    expect((screen.getByLabelText('规则说明') as HTMLTextAreaElement).value).toBe('尚未保存的编辑')
    expect(screen.queryByText(/已保存 v/)).toBeNull()
    expect(screen.getByText('重新读取版本')).toBeTruthy()
    expect(ruleSettingsApi.save).toHaveBeenCalledTimes(1)
  })

  it('exposes read-only current and historical definitions for a non-editor', async () => {
    vi.mocked(ruleSettingsApi.list).mockResolvedValue({
      items: [newer], count: 1, group_count: 1, can_edit: false, save_reexecutes_tasks: false,
    })
    vi.mocked(ruleSettingsApi.get).mockResolvedValue(newer)
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([newer, row])
    mount()
    fireEvent.click(await screen.findByText('查看'))
    await screen.findByText('当前账号可查看规则；维护操作需要经办人或复核人角色。')
    expect(screen.queryByText('保存为新版本')).toBeNull()
    fireEvent.mouseDown(screen.getByRole('combobox', { name: '查看版本历史' }))
    fireEvent.click(await screen.findByText(/v1 · 规则基线 ·/))
    await screen.findByText('正在查看不可变的历史版本，仅可读取。')
    fireEvent.click(screen.getByText('规则说明与 AI 检查提示'))
    expect((screen.getByLabelText('规则说明') as HTMLTextAreaElement).value).toBe(row.description)
    expect((screen.getByLabelText('规则说明') as HTMLTextAreaElement).disabled).toBe(true)
    expect(screen.queryByText('保存为新版本')).toBeNull()
    expect(ruleSettingsApi.save).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '启用这项检查' })).toBeNull()
    expect(screen.queryByRole('button', { name: '停用这项检查' })).toBeNull()
  })

  it('ignores a delayed drawer response and reloads a fresh version after a read failure', async () => {
    let resolve!: (value: RuleRevision) => void
    vi.mocked(ruleSettingsApi.get).mockImplementationOnce(() => new Promise(done => { resolve = done }))
    mount()
    fireEvent.click(await screen.findByText('编辑'))
    await waitFor(() => expect(ruleSettingsApi.get).toHaveBeenCalledTimes(1))
    fireEvent.click(await screen.findByRole('button', { name: /关\s*闭/ }))
    await act(async () => { resolve(row) })
    // Drawer may retain its hidden subtree; the stale result must not populate its form.
    expect(screen.queryByLabelText('规则说明')).toBeNull()
    vi.mocked(ruleSettingsApi.list).mockRejectedValue(new Error('目录读取失败'))
    fireEvent.click(screen.getByText('刷新目录'))
    await screen.findByText('目录读取失败')

    vi.mocked(ruleSettingsApi.get).mockResolvedValue(newer)
    vi.mocked(ruleSettingsApi.history).mockResolvedValue([newer, row])
    fireEvent.click(screen.getByText('编辑'))
    await screen.findByRole('combobox', { name: '查看版本历史' })
    fireEvent.click(screen.getByText('规则说明与 AI 检查提示'))
    expect((screen.getByLabelText('规则说明') as HTMLTextAreaElement).value).toBe(newer.description)
    expect((screen.getByLabelText('AI 检查提示') as HTMLTextAreaElement).value).toBe(newer.ai_prompt)
    expect(ruleSettingsApi.get).toHaveBeenCalledTimes(2)
    expect(ruleSettingsApi.save).not.toHaveBeenCalled()
  })
})
