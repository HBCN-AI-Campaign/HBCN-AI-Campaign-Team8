import { App } from 'antd'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import { buildGlossaryIndex } from '@/views/task-object/glossary/glossaryData'
import type { BusinessReviewRun } from '@/types'

describe('当前审核结果的术语释义', () => {
  it('只读结论与完整分析复用词条解释，不增加审核请求', async () => {
    const onRefresh = vi.fn()
    const review: BusinessReviewRun = {
      run_id: 1, task_code: 'ISOLATED', status: 'needs_review', is_current: true,
      findings: [{ finding_id: 'R1', rule_id: 'R1', rule_name: '金额检查', tier: 'strong_rule',
        dimension: '授信', status: 'needs_review', raw_status: 'warn', requires_resolution: true,
        risk_level: 'high', why: '请核对提款金额。', suggestion: '还需检查汇款附言。', evidence: [] }],
      decision_model: { status: 'completed', threshold: 0.9 }, advisories: {},
    }
    render(<App><BusinessReviewPanel code="ISOLATED" review={review} loading={false}
      onRefresh={onRefresh} onReviewChanged={vi.fn()} canReview={false} hideExecution
      glossary={buildGlossaryIndex([{ term: '提款', definition: '本次资金提用。' },
        { term: '汇款附言', definition: '汇款用途说明。' }])} /></App>)
    fireEvent.click(await screen.findByRole('button', { name: '术语：提款' }))
    expect(await screen.findByText('本次资金提用。')).toBeTruthy()
    fireEvent.click(screen.getByText('完整分析与提醒'))
    fireEvent.click(await screen.findByRole('button', { name: '术语：汇款附言' }))
    expect(await screen.findByText('汇款用途说明。')).toBeTruthy()
    expect(onRefresh).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '重新审核本项' })).toBeNull()
  })
})
