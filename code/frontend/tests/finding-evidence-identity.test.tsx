import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import { findingEvidenceRows } from '@/views/task-object/reviewEvidence'
import { countRisks, findingRisk } from '@/views/task-object/reviewRisk'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

afterEach(cleanup)
const source = (number: string, type = 'COMMERCIAL_CONTRACT') => ({
  doc_code: `${type}-${number}`, pdf_file: `isolated/${type}-${number}.pdf`, page: 3,
})
const finding = (rule: string, payment: string, material: string, value: string) => ({
  ...syntheticFinding('needs_review'), finding_id: `${rule}__payment:PAYMENT_INSTRUCTION-${payment}`,
  rule_id: rule, rule_name: rule, risk_level: 'medium' as const, reason: `支付${payment}结论`,
  evidence: [['合同', '旧中间值', '', source(material)]],
  evidence_refs: [{ doc_code: source(material).doc_code, page: 3, text: value }],
})

it.each(['R20S01', 'R24S01', 'R24S04', 'R24S05', 'R24S06', 'R24S08', 'R25S01', 'R25S06', 'R26S01', 'R26S05', 'R27S02', 'R28S01', 'R28S02', 'R29S01', 'R32S01', 'R33S01'])('%s binds each payment and page-only original to its own final evidence', rule => {
  const onLocate = vi.fn()
  const findings = [finding(rule, '01', '02', '本笔最终值300000'), finding(rule, '02', '01', '本笔最终值200000')]
  const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App><BusinessReviewPanel
    code="ISOLATED" inline review={{ ...syntheticRun, run_id: 24, findings }} loading={false}
    canReview={false} onRefresh={vi.fn()} onReviewChanged={vi.fn()} onLocate={onLocate} />
  </App></ConfigProvider>)
  expect(screen.getByText('支付指令 01')).toBeTruthy()
  expect(screen.getByText('支付指令 02')).toBeTruthy()
  expect(screen.queryByText(/旧中间值/)).toBeNull()
  for (const [index, f] of findings.entries()) {
    const section = view.container.querySelector(`[id="business-finding-${f.finding_id}"]`) as HTMLElement
    expect(within(section).getByText(f.evidence_refs[0].text)).toBeTruthy()
    const buttons = within(section).getAllByRole('button', { name: '查看原文' })
    expect(buttons).toHaveLength(1)
    fireEvent.click(buttons[0])
    expect(onLocate).toHaveBeenNthCalledWith(index + 1, expect.objectContaining(source(index === 0 ? '02' : '01')))
    expect(onLocate.mock.calls[index][0].bbox).toBeUndefined()
  }
})

it('preserves saved historical paths and final quotes without copying old coordinates or newer values', () => {
  const f = finding('R28S02', '01', '02', '本轮最终引文')
  const before = JSON.stringify(f)
  const [row] = findingEvidenceRows(f, [{ doc_code: 'COMMERCIAL_CONTRACT-02', pdf_file: 'newer/replacement.pdf' }])
  expect(row.source?.pdf_file).toBe('isolated/COMMERCIAL_CONTRACT-02.pdf')
  expect(row.source?.bbox).toBeUndefined()
  expect(row.text).toBe('本轮最终引文')
  expect(JSON.stringify(f)).toBe(before)
  expect(findingEvidenceRows({ ...f, evidence: [] })[0].source?.pdf_file).toBeUndefined()
})

it('excludes currently disabled historical risk while retaining its actual conclusion and original', () => {
  const f = { ...finding('R32S01', '02', '01', '历史账号引文'), risk_level: 'high' as const,
    current_rule_configuration: { enabled: false, version: 2, applied: false, pending_review: true, notice: '当前配置已停用，旧版结果保留。' } }
  expect(findingRisk(f)).toBeNull()
  expect(countRisks([f]).high).toBe(0)
  render(<ConfigProvider><App><BusinessReviewPanel code="ISOLATED" inline
    review={{ ...syntheticRun, findings: [f] }} loading={false} canReview onRefresh={vi.fn()} onReviewChanged={vi.fn()} />
  </App></ConfigProvider>)
  expect(screen.getByText('已停用')).toBeTruthy()
  expect(screen.queryByText('高风险')).toBeNull()
  const history = screen.getByText('历史结论与依据（当前已停用）').closest('details')!
  expect(history.open).toBe(false)
  expect(within(history).getByText('历史账号引文')).toBeTruthy()
  expect(screen.queryByRole('button', { name: /重新审核本项/ })).toBeNull()
  expect(f.risk_level).toBe('high')
})

it('opens legacy saved evidence without borrowing a newer original for references missing a run identity', () => {
  const f = { ...finding('R28S02', '01', '02', '旧轮次引文'), evidence: [] }
  render(<ConfigProvider><App><BusinessReviewPanel code="ISOLATED" inline
    documents={[{ doc_code: 'COMMERCIAL_CONTRACT-02', pdf_file: 'latest.pdf' }]}
    review={{ ...syntheticRun, run_id: undefined, findings: [f] }} loading={false} canReview={false}
    onRefresh={vi.fn()} onReviewChanged={vi.fn()} /></App></ConfigProvider>)
  expect(screen.getByText('旧轮次引文')).toBeTruthy()
  expect(screen.queryByRole('button', { name: '查看原文' })).toBeNull()
})
