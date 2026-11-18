import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useEffect, useRef, type ComponentProps } from 'react'
import ReviewPanel from '@/views/task-object/BusinessReviewPanel'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import { api } from '@/api'
import type { BusinessReviewRun, FieldSource } from '@/types'

// Exercise the same page-owned reader used by TaskObjectView, with a controlled panel.
function BusinessReviewPanel(props: Omit<ComponentProps<typeof ReviewPanel>, 'review' | 'loading' | 'onRefresh' | 'onReviewChanged'>
  & { onReviewChanged?: (run: BusinessReviewRun) => void }) {
  const snapshot = useBusinessReview(props.code)
  const changed = useRef(props.onReviewChanged)
  changed.current = props.onReviewChanged
  useEffect(() => { if (snapshot.review) changed.current?.(snapshot.review) }, [snapshot.review])
  return <ReviewPanel {...props} review={snapshot.review} loading={snapshot.loading}
    onRefresh={snapshot.load} onReviewChanged={snapshot.applyReview} />
}

vi.mock('@/api', () => ({ api: {
  businessReview: vi.fn(),
  runBusinessReview: vi.fn(),
  resolveBusinessReview: vi.fn(),
  businessReviewAdvice: vi.fn(),
} }))

const base: BusinessReviewRun = {
  run_id: 1,
  task_code: 'TASK-1',
  status: 'needs_review',
  is_current: true,
  findings: [{
    finding_id: 'SUPPORTING__BUYER',
    tier: 'strong_rule',
    rule_id: 'SUPPORTING__BUYER',
    rule_name: '买方一致且等于借款人',
    dimension: 'C',
    status: 'needs_review',
    raw_status: 'warn',
    requires_resolution: true,
    why: 'V2 与字段梳理表口径存在冲突。',
    suggestion: '核对冲突原文并人工确认。',
    evidence: [
      ['FOL 借款人', '企业甲', ''],
      ['发票买方', '企业乙', 'bad', { doc_id: 8, doc_code: 'IV1', type_code: 'PROFORMA_INVOICE',
        field_key: 'buyer', pdf_file: 'uploads/test/invoice.pdf', page: 2, bbox: [0.1, 0.2, 0.4, 0.3] }],
    ],
    business_conflict: 'BUYER_BORROWER_RULE_CONFLICT',
  }],
  decision_model: { status: 'not_configured', threshold: 0.9 },
  advisories: {},
}

function mount(onLocate?: (source?: FieldSource | null) => void, canReview = true) {
  return render(<ConfigProvider><App><BusinessReviewPanel code="TASK-1" canReview={canReview} onLocate={onLocate} /></App></ConfigProvider>)
}

it('shows actual external citations beside an existing comparison without requiring full analysis to be opened', () => {
  const review = { ...base, findings: [{ ...base.findings[0], risk_level: 'medium' as const,
    evidence_refs: [{ text: '本次法规实际引文', page: null, verification_status: 'verified', source_kind: 'external_excerpt',
      retrieval_source: { source_type: 'pkulaw', tool_name: 'pkulaw-law-search_get_article', document: '本次法规',
        source_url: 'https://pkulaw.com/chl/test.html' } }] }] } as BusinessReviewRun
  render(<ConfigProvider><App><ReviewPanel code="TASK-1" review={review} loading={false} canReview={false}
    onRefresh={vi.fn()} onReviewChanged={vi.fn()} hasComparisonTable comparisonTable={<p>原有比较表</p>} /></App></ConfigProvider>)
  expect(screen.getByText('原有比较表')).toBeTruthy()
  expect(screen.getByText('北大法宝').closest('details')).toBeNull()
  expect(screen.getAllByText('本次法规实际引文')).toHaveLength(1)
})

describe('business review panel', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(api.businessReview).mockResolvedValue(base)
    vi.mocked(api.resolveBusinessReview).mockImplementation(async (_code, _id, _action, reason) => ({
      ...base,
      status: 'ready_for_approval',
      findings: [{ ...base.findings[0], requires_resolution: false, resolution: {
        action: 'acknowledge', reason, actor_id: 2, actor_name: '审核人', recorded_at: '2026-10-23T00:00:00Z',
      } }],
    }))
  })

  it('统一后端状态：当前版本不存在时，队列失败仍提供真实重试入口', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false, execution: {
      id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'failed', attempts: 3, retryable: true,
    } })
    vi.mocked(api.runBusinessReview).mockResolvedValue({ ...base, is_current: false, execution: {
      id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'queued', attempts: 3, retryable: false,
    } })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /重试审核/ }))
    await screen.findByText('审核执行：排队中')
    expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('TASK-1')
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
  })

  it('中断不可恢复文案：服务端禁止重试时既无按钮也不宣称可重试', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false,
      decision_model: { status: 'interrupted', threshold: .9 }, execution: {
        id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'interrupted', attempts: 1, retryable: false,
      },
    })
    mount()
    await screen.findByText('审核执行：已中断')
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
    expect(screen.queryByText(/可重试/)).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('失活投影：展示服务端等待恢复说明，原生doing不启用重试', async () => {
    const detail = '后台执行进程已失活，等待后台恢复。'
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false,
      decision_model: { status: 'interrupted', threshold: .9 }, execution: {
        id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'interrupted', attempts: 1,
        retryable: false, detail, recovery_pending: true, native_status: 'doing',
        last_heartbeat: '2026-10-29T00:00:00Z',
      },
    })
    mount()
    await screen.findByText(detail)
    expect(screen.queryByText('执行状态来自服务器队列；执行结束不代表业务审核通过。')).toBeNull()
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
    expect(screen.queryByText(/取消|重新上传|可重试/)).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('统一后端状态：只读轮询由后台执行状态驱动，不自动发起审核', async () => {
    vi.mocked(api.businessReview).mockResolvedValueOnce({ ...base, execution: {
      id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'running', attempts: 1, retryable: false,
    } }).mockResolvedValue({ ...base, execution: {
      id: 'a'.repeat(32), job_id: 1, stage: 'review', status: 'completed', attempts: 1, retryable: false,
    } })
    render(<ConfigProvider><App><BusinessReviewPanel code="TASK-1" canReview /></App></ConfigProvider>)
    await screen.findByText('审核执行：处理中')
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
    await screen.findByText('审核执行：已结束', {}, { timeout: 5000 })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it.each(['partial', 'failed', 'error', 'interrupted', 'unknown'])('单轮减法：当前%s复用已有审核入口，挂载不自动重跑', async status => {
    const reason = `隔离执行原因-${status}`
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, decision_model: { status, threshold: .9, reason } })
    vi.mocked(api.runBusinessReview).mockResolvedValue({ ...base, decision_model: { status: 'completed', threshold: .9 } })
    mount()
    const retry = await screen.findByRole('button', { name: /重试审核/ })
    expect(screen.getByText(reason)).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    fireEvent.click(retry)
    await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('TASK-1'))
  })

  it('单轮减法：汇总完成但存在明确技术失败时保留恢复入口', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base,
      decision_model: { status: 'completed', threshold: .9 },
      findings: [{ ...base.findings[0], c1_review: { status: 'needs_review', service_error: 'isolated_sdk_failure' } }],
    })
    mount()
    expect(await screen.findByRole('button', { name: /重试审核/ })).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('单轮减法：只读角色看到部分失败原因但不能重跑', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base,
      decision_model: { status: 'partial', threshold: .9, reason: '隔离部分失败原因' },
    })
    mount(undefined, false)
    expect(await screen.findByText('隔离部分失败原因')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('单轮减法：读取失败后仅显式刷新既有状态，不自动提交审核', async () => {
    vi.mocked(api.businessReview).mockRejectedValueOnce(new Error('isolated unavailable')).mockResolvedValue(base)
    mount(undefined, false)
    expect(await screen.findByText('业务审核结果暂不可用')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '刷新审核状态' }))
    expect(await screen.findByText('待人工核实')).toBeTruthy()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it.each([true, false, undefined, null])('本轮接线：retryable=%s优先后端，旧响应可空兼容', async retryable => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, retryable,
      decision_model: { status: retryable === true ? 'completed' : 'partial', threshold: .9 },
    })
    mount()
    await screen.findByText('待人工核实')
    expect(Boolean(screen.queryByRole('button', { name: /重试审核/ }))).toBe(retryable !== false)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it.each([undefined, null, '隔离硬矛盾禁止处置'])('本轮接线：登记处置只服从resolution_blocked_reason=%s', async resolution_blocked_reason => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, findings: [{ ...base.findings[0],
      completion_blocked_reason: '隔离差异须留痕才能终审', resolution_blocked_reason,
    }] })
    mount()
    await screen.findByText('待人工核实')
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText('隔离差异须留痕才能终审')).toBeTruthy()
    expect(Boolean(screen.queryByRole('button', { name: /确认已核实/ }))).toBe(!resolution_blocked_reason)
    expect(screen.queryByText(/此项不能通过登记已处理解除/)).toBeNull()
    if (resolution_blocked_reason) expect(screen.getByText(`处置限制：${resolution_blocked_reason}`)).toBeTruthy()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  })

  it('只读刷新将同一持久快照通知父页，不重跑审核', async () => {
    const onReviewChanged = vi.fn()
    render(<ConfigProvider><App><BusinessReviewPanel code="TASK-1" canReview={true} onReviewChanged={onReviewChanged} /></App></ConfigProvider>)
    await waitFor(() => expect(onReviewChanged).toHaveBeenLastCalledWith(base))
    const next = { ...base, run_id: 46, findings: [] }
    vi.mocked(api.businessReview).mockResolvedValue(next)
    expect(screen.queryByRole('button', { name: '刷新审核状态' })).toBeNull()
    expect(onReviewChanged).toHaveBeenLastCalledWith(base)
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  })

  it('discards an earlier task read after the panel switches tasks', async () => {
    let finishOld!: (run: BusinessReviewRun) => void
    vi.mocked(api.businessReview).mockImplementation(code => code === 'TASK-1'
      ? new Promise(resolve => { finishOld = resolve })
      : Promise.resolve({ ...base, task_code: 'TASK-2', run_id: 46, findings: [] }))
    const changed = vi.fn()
    const view = render(<App><BusinessReviewPanel code="TASK-1" canReview={false} onReviewChanged={changed} /></App>)
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledWith('TASK-1', { silent: false }))
    view.rerender(<App><BusinessReviewPanel code="TASK-2" canReview={false} onReviewChanged={changed} /></App>)
    await waitFor(() => expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ task_code: 'TASK-2' })))
    await act(async () => finishOld(base))
    expect(changed).toHaveBeenCalledTimes(1)
    expect(changed).toHaveBeenLastCalledWith(expect.objectContaining({ task_code: 'TASK-2' }))
    expect(screen.queryByText('买方一致且等于借款人')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('distinguishes explicit AI execution errors from parsing diagnostics and evidence gaps without changing four-state results', async () => {
    const technical = ['BRANCH', 'TRANCHE', 'PURPOSE'].map(rule => ({
      ...base.findings[0], finding_id: rule, rule_id: rule, rule_name: rule,
      status: 'needs_review' as const, why: 'SDK JSON原始失败原因', reason: 'SDK JSON原始失败原因',
      c1_review: { status: 'needs_review' as const, reason: 'SDK JSON原始失败原因', service_error: 'invalid_sdk_item' },
    }))
    const parsing = { ...base.findings[0], finding_id: 'PARSING_READY', rule_id: 'PARSING_READY', rule_name: '材料识别检查', status: 'needs_review' as const }
    const gap = { ...base.findings[0], finding_id: 'GAP', rule_id: 'GAP', rule_name: '证据不足项', status: 'needs_review' as const, reason: 'SDK JSON文字只作原原因，不据文字猜技术失败' }
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, findings: [...technical, parsing, gap] })
    mount(undefined, false)
    expect(await screen.findByText(/3 项 AI 执行失败，已有结果已保留/)).toBeTruthy()
    expect(screen.getByText('材料识别检查')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /BRANCH/ }))
    expect(screen.queryByText('SDK JSON原始失败原因')).toBeNull()
    expect(screen.getByText('AI 返回的结果不完整，请重新审核本项。')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /证据不足项/ }))
    expect(screen.getByText(gap.reason)).toBeTruthy()
    expect(technical.every(finding => finding.status === 'needs_review')).toBe(true)
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  })

  it('separates persisted identity, status, reminder and flat evidence without inventing a location', async () => {
    const onLocate = vi.fn()
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, run_id: 45, findings: [{ ...base.findings[0],
      status: 'pass', requires_resolution: false, business_conflict: undefined,
      reason: '合成初判通过', reminder: '合成提醒仍需核对', route: 'llm_fallback',
      evidence_refs: [
        { doc_code: 'DI', field_key: 'purpose', value: '合成货款', page: 2, bbox: [.1, .2, .4, .5] },
        { doc_code: 'IV', field_key: 'goods', value: '合成商品' },
      ],
    }] })
    render(<App><BusinessReviewPanel code="TASK-1" canReview={false} onLocate={onLocate}
      documents={[{ doc_code: 'DI', pdf_file: 'uploads/di.pdf' }, { doc_code: 'IV', pdf_file: 'uploads/iv.pdf' }]} /></App>)
    expect(await screen.findByText('审核批次：45 · 当前材料版本')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText('通过')).toBeTruthy()
    expect(screen.getByText('人工提醒')).toBeTruthy()
    expect(screen.getByText('合成提醒仍需核对')).toBeTruthy()
    fireEvent.click(screen.getByText('审核过程'))
    expect(screen.getByText(/规则标识：SUPPORTING__BUYER/)).toBeTruthy()
    expect(screen.getByText('初判路径：llm_fallback')).toBeTruthy()
    expect(screen.getByText('AI 引用与证据说明')).toBeTruthy()
    expect(screen.queryByText('材料证据（本轮初判引用）')).toBeNull()
    expect(screen.queryByText('待人工核实')).toBeNull()
    expect(screen.getByText(/第 2 页 · BBox 0.1, 0.2, 0.4, 0.5/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '定位原文' }))
    expect(onLocate).toHaveBeenLastCalledWith(expect.objectContaining({ pdf_file: 'uploads/di.pdf', page: 2, bbox: [.1, .2, .4, .5] }))
    expect(screen.getByText(/IV · 无法定位/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看原件（无法定位）' }))
    expect(onLocate).toHaveBeenLastCalledWith(expect.objectContaining({ pdf_file: 'uploads/iv.pdf' }))
    expect(onLocate.mock.calls.at(-1)?.[0].bbox).toBeUndefined()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  })
  it('keeps benchmark-related run45 rule identities separate without fabricating a missing eighth finding', async () => {
    // Synthetic statuses only; these are finding identities present in the saved run45.
    const ids = ['SUPPORTING__GOODS_OR_SERVICE', 'SUPPORTING__PURPOSE_COVERAGE',
      'DRAWDOWN_VS_FACILITY_LETTER__FACILITY', 'DRAWDOWN_VS_FACILITY_LETTER__CURRENCY',
      'DRAWDOWN_VS_FACILITY_LETTER__PURPOSE', 'SUPPORTING__GOODS_FOL_PURPOSE', 'DRAWDOWN_VS_PAYMENT__AMOUNT']
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, run_id: 45, findings: ids.map((id, i) => ({
      ...base.findings[0], finding_id: id, rule_id: id, rule_name: `合成规则 ${i + 1}`,
      business_conflict: undefined, evidence: [],
    })) })
    mount(undefined, false)
    await screen.findByText('审核批次：45 · 当前材料版本')
    for (const id of ids) expect(screen.getByText(id)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: /合成规则/ })).toHaveLength(7)
    fireEvent.click(screen.getByRole('button', { name: /合成规则 1/ }))
    expect(screen.getByText('本项未提供材料证据，无法定位。')).toBeTruthy()
    expect(screen.queryByText('AMOUNT_REQUIRED')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('never binds historical flat evidence to a current document with the same code', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false, findings: [{ ...base.findings[0],
      evidence_refs: [{ doc_code: 'DI', field_key: 'purpose', value: '旧版合成引用', page: 2, bbox: [.1, .2, .4, .5] }],
    }] })
    render(<App><BusinessReviewPanel code="TASK-1" canReview={false}
      documents={[{ doc_code: 'DI', pdf_file: 'uploads/current.pdf' }]} /></App>)
    await screen.findByText('审核批次：1 · 历史材料版本')
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText(/DI · 无法定位/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '定位原文' })).toBeNull()
    expect(screen.queryByRole('button', { name: '查看原件（无法定位）' })).toBeNull()
  })
  it('retains original evidence when the AI reference list is empty and labels its origin', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, findings: [{ ...base.findings[0], evidence_refs: [] }] })
    const locate = vi.fn()
    mount(locate, false)
    fireEvent.click(await screen.findByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText('材料证据（原规则记录，不代表 AI 已核验）')).toBeTruthy()
    expect(screen.getByText('FOL 借款人：企业甲')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '定位原文' }))
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ pdf_file: 'uploads/test/invoice.pdf', page: 2 }))
    expect(screen.getByText('待人工核实')).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('keeps a pass with a reminder as pass and displays its independent reason and route', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, findings: [{ ...base.findings[0],
      status: 'pass', requires_resolution: false, reason: 'SDK按实际上下文判断一致',
      reminder: '请最后核对签章', route: 'llm_fallback', confidence: .85,
      c1_review: { status: 'not_applicable', reason: '本项无需进一步核查' },
      hard_rule_difference: true, rule_result_before_c1: { status: 'fail' },
    }] })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText('SDK按实际上下文判断一致')).toBeTruthy()
    expect(screen.getByText('请最后核对签章')).toBeTruthy()
    fireEvent.click(screen.getByText('审核过程'))
    expect(screen.getByText('初判路径：llm_fallback')).toBeTruthy()
    expect(screen.getByText('C1 复核：不适用 · 本项无需进一步核查')).toBeTruthy()
    expect(screen.getByText('硬规则与 AI 初判存在差异')).toBeTruthy()
    expect(screen.queryByText('待人工核实')).toBeNull()
  })

  it('shows source conflicts as human review and records the reviewer reason', async () => {
    const onLocate = vi.fn()
    mount(onLocate)
    expect(await screen.findByText('待人工核实')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByText('V2 与字段梳理表口径存在冲突。')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '定位原文' }))
    expect(onLocate).toHaveBeenCalledWith(expect.objectContaining({ field_key: 'buyer', page: 2 }))
    fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
    fireEvent.change(screen.getByPlaceholderText('填写核实依据或例外审批理由'), { target: { value: '按原文核验完成' } })
    fireEvent.click(screen.getByRole('button', { name: '保存处置' }))
    await waitFor(() => expect(api.resolveBusinessReview).toHaveBeenCalledWith(
      'TASK-1', 'SUPPORTING__BUYER', 'acknowledge', '按原文核验完成',
    ))
    expect(await screen.findByText('审核人：按原文核验完成')).toBeTruthy()
  })

  it('keeps stale findings read-only while preserving the exact PDF locator', async () => {
    const onLocate = vi.fn()
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false })
    mount(onLocate)

    expect(await screen.findByText('材料已变更，结论失效')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    fireEvent.click(screen.getByRole('button', { name: '定位原文' }))

    expect(onLocate).toHaveBeenCalledWith({
      doc_id: 8,
      doc_code: 'IV1',
      type_code: 'PROFORMA_INVOICE',
      field_key: 'buyer',
      pdf_file: 'uploads/test/invoice.pdf',
      page: 2,
      bbox: [0.1, 0.2, 0.4, 0.3],
    })
    expect(screen.queryByRole('button', { name: '请求 AI 参考' })).toBeNull()
    expect(screen.queryByRole('button', { name: '确认已核实' })).toBeNull()
    expect(screen.queryByRole('button', { name: '登记人工例外' })).toBeNull()
  })

  it('keeps archived findings readable without review mutation controls', async () => {
    mount(undefined, false)

    expect(await screen.findByText('待人工核实')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /买方一致且等于借款人/ }))
    expect(screen.getByRole('button', { name: '定位原文' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '重新运行审核' })).toBeNull()
    expect(screen.queryByRole('button', { name: '请求 AI 参考' })).toBeNull()
    expect(screen.queryByRole('button', { name: '确认已核实' })).toBeNull()
  })

  it('recovers the persisted review after a run timeout without reposting', async () => {
    const recovered: BusinessReviewRun = {
      ...base,
      run_id: 2,
      decision_model: { status: 'awaiting_review', threshold: 0.9, executed_nodes: 3, decided_nodes: 0, provisional_nodes: 3, unknown_nodes: 2 },
    }
    vi.mocked(api.runBusinessReview).mockRejectedValueOnce(new Error('timeout'))
    vi.mocked(api.businessReview).mockResolvedValueOnce({ ...base, decision_model: { ...base.decision_model, status: 'failed' } }).mockResolvedValueOnce(recovered)
    mount()
    await screen.findByText('待人工核实')
    fireEvent.click(screen.getByRole('button', { name: /重试审核/ }))
    await waitFor(() => expect(screen.getByText(/AI 已执行 3/)).toBeTruthy(), { timeout: 5000 })
    expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })

  it('pending状态只读取快照，不把付费重跑作为正常流程步骤', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, decision_model: { ...base.decision_model, status: 'pending' } })
    mount()
    await screen.findByText('此版本尚无AI审核结果')
    expect(screen.queryByRole('button', { name: /重试审核|重新运行审核/ })).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /开始初审/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '刷新审核状态' })).toBeNull()
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('历史待启动任务一次开始初审只调用统一业务处理入口', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, status: 'not_run',
      decision_model: { ...base.decision_model, status: 'not_run' } })
    vi.mocked(api.runBusinessReview).mockResolvedValue({ ...base, decision_model: { ...base.decision_model, status: 'completed' } })
    mount()
    fireEvent.click(await screen.findByRole('button', { name: /开始初审/ }))
    await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledTimes(1))
    expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
  })

  it.each(['completed', 'partial'])('旧版%s结果保留主动开始当前初审入口，挂载不付费', async status => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...base, is_current: false,
      decision_model: { ...base.decision_model, status } })
    vi.mocked(api.runBusinessReview).mockResolvedValue({ ...base, is_current: true,
      decision_model: { ...base.decision_model, status: 'completed' } })
    mount()
    const start = await screen.findByRole('button', { name: /开始初审/ })
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    fireEvent.click(start)
    await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledTimes(1))
  })
})
