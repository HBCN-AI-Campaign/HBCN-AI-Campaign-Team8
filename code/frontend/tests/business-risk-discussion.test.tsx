import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import RiskDiscussion, { riskQuestion } from '../src/business-review/RiskDiscussion'
import type { ReviewFinding } from '../src/business-review/types'
import type { AssistantMessage } from '../src/assistant/types'

const state = vi.hoisted(() => ({ send: vi.fn(), stop: vi.fn(), messages: [] as AssistantMessage[], error: '' }))
vi.mock('../src/assistant/useAssistant', () => ({ useAssistant: () => ({ ...state,
  loading: false, switching: false, sending: false, activeRun: null, notice: '', capabilities: { configured: true },
}) }))
const finding: ReviewFinding = { id: 'T01:IV1', rule_id: 'T01', name: '合同编号关联', group: '贸易',
  rule_source: '支持性文件检查!C2:C3', status: 'fail', reason: '合同 AB，发票 XY，编号不同', lane: 'rule', route: 'none',
  original_status: null, model_version: null, probability: null, notes: [], evidence: [{
    ref: 'IV1.contract_no', doc_code: 'IV1', field: 'contract_no', value: 'XY', quote: '合同号 XY',
    file: 'uploads/case/invoice.pdf', page: 1, bbox: null, confidence: .99, verification: 'ocr',
  }],
}
beforeEach(() => { vi.clearAllMocks(); state.messages = []; state.error = '' })

describe('discussion bound to a business finding', () => {
  it('carries the case, version, exact finding and source without starting a chat automatically', async () => {
    render(<RiskDiscussion code="CASE10" digest="current-version" finding={finding} onClose={vi.fn()} />)
    expect(state.send).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '发送此项问题' }))
    await waitFor(() => expect(state.send).toHaveBeenCalledOnce())
    const prompt = state.send.mock.calls[0][0]
    for (const text of ['CASE10', 'current-version', 'T01:IV1', 'IV1.contract_no', 'uploads/case/invoice.pdf', '本次讨论不改变审核结论']) {
      expect(prompt).toContain(text)
    }
  })
  it('passes the T06 source conflict to AI as advisory context and keeps the result pending', () => {
    const t06: ReviewFinding = { ...finding, id: 'T06', rule_id: 'T06', name: '买方与借款人',
      rule_source: '支持性文件检查!C8', status: 'pending', reason: '原表买方行疑似重复卖方描述' }
    const prompt = riskQuestion('CASE10', 'current-version', t06, '这行规则应如何理解？')
    for (const text of [
      '贷款文件比对要求- V2 20261013.xlsx',
      '支持性文件检查!B8:C8',
      '贷款文件比对要求-字段梳理（诸葛）.xlsx',
      '支持性文件交叉校验!A9:C9',
      '所有销售方名称都要相符，且与借款人相符',
      '所有收货方名称都要相符，且与借款人相符',
      '整理版不是已批准的规则变更',
      '未确认前保持待核实',
      '本次讨论不改变审核结论',
    ]) expect(prompt).toContain(text)
    expect(prompt).toContain('审核人员的问题：这行规则应如何理解？')
  })
  it('shows an interrupted answer and its evidence limitation instead of presenting a final conclusion', () => {
    state.error = '模型未就绪'
    state.messages = [{ id: 'reply', role: 'assistant', content: '需要核对原始合同', status: 'error', citations: [],
      steps: [{ key: 'citation-warning', label: '引用缺失', detail: '未获得可验证的原件引用', status: 'error' }] }]
    render(<RiskDiscussion code="CASE10" digest="current-version" finding={finding} onClose={vi.fn()} />)
    expect(screen.getByText('模型未就绪')).toBeTruthy()
    expect(screen.getByText('未获得可验证的原件引用')).toBeTruthy()
    expect(screen.getByText('本轮答复未完成，请核实后重新提问。')).toBeTruthy()
  })
  it('bounds long context and explicitly states the omitted material', () => {
    const question = riskQuestion('CASE10', 'current-version', { ...finding, reason: '长材料'.repeat(4000) }, '需要补什么？')
    expect(question.length).toBeLessThan(6500)
    expect(question).toContain('部分内容未传入')
    expect(question).toContain('审核人员的问题：需要补什么？')
  })
})
