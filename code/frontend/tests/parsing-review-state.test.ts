import { describe, expect, it } from 'vitest'
import { fieldReview } from '@/parsing/fieldReview'
import type { ParsedField } from '@/types'

const machine: ParsedField = { key: 'amount', label: '金额', kind: 'currency', value: '12000000.00', status: 'accepted', confidence: .99 }

describe('字段更正提交提示', () => {
  it('已接纳字段更正允许空说明，恢复原值即恢复机器状态', () => {
    const changed = { ...machine, value: '12000000.01' }
    expect(fieldReview(changed, machine)).toMatchObject({ edited: true, blocked: false, pending: false, label: '已更正（说明可空，保存留痕）' })
    expect(fieldReview({ ...changed, confirmation_reason: '  ' }, machine).blocked).toBe(false)
    expect(fieldReview({ ...changed, confirmation_reason: '对照原件更正末位' }, machine)).toMatchObject({ blocked: false, pending: false, label: '核实说明已填写' })
    expect(fieldReview(machine, machine)).toMatchObject({ edited: false, blocked: false, pending: false, label: '已识别' })
    expect(machine.value).toBe('12000000.00')
  })

  it('空值与零值均不由说明门槛拦截', () => {
    for (const value of [null, '']) expect(fieldReview({ ...machine, value, confirmation_reason: '已核对' }, machine).blocked).toBe(false)
    expect(fieldReview({ ...machine, value: '0', confirmation_reason: '已核对零值' }, machine).blocked).toBe(false)
  })

  it('保留未决空值而未更正时可保存待核实，候选载入不自动确认', () => {
    const missing: ParsedField = { ...machine, value: null, status: 'needs_review' }
    expect(fieldReview(missing, missing)).toMatchObject({ blocked: false, pending: true })
    expect(fieldReview({ ...missing, value: '123.00' }, missing)).toMatchObject({ blocked: false, pending: true })
  })

  it('逐行明细按值比较，保留金额精度与行顺序差异', () => {
    const rows: ParsedField = { ...machine, kind: 'json', value: [{ description: '货品', amount: '90071992547409.93' }] }
    expect(fieldReview({ ...rows, value: [{ amount: '90071992547409.93', description: '货品' }] }, rows).edited).toBe(false)
    expect(fieldReview({ ...rows, value: [{ description: '货品', amount: '90071992547409.94' }] }, rows).blocked).toBe(false)
    const list: ParsedField = { ...machine, kind: 'list', value: ['01', '02'] }
    expect(fieldReview({ ...list, value: ['02', '01'] }, list).blocked).toBe(false)
    expect(fieldReview({ ...machine, value: 12000000 }, machine).edited).toBe(true)
  })

  it('未决字段显示具体原因，识别失败不得说成原件没有', () => {
    const base: ParsedField = { ...machine, value: null, status: 'missing' }
    expect(fieldReview({ ...base, absence_kind: 'not_present' }, base).label).toBe('原件未见此字段')
    expect(fieldReview({ ...base, absence_kind: 'ocr_unreadable' }, base).label).toBe('本页未能识别，不能判定原件有无')
    expect(fieldReview({ ...base, absence_kind: 'low_ocr_score' }, base).label).toBe('识别分数偏低，需看原图')
    expect(fieldReview({ ...base, absence_kind: 'obscured' }, base).label).toBe('原件遮挡或标记不明')
    expect(fieldReview({ ...base, absence_kind: 'unknown' }, base).label).toBe('证据不足，无法判定')
  })

  it('已识别与候选冲突字段不带缺失原因，旧响应仍回落到通用文案', () => {
    expect(fieldReview({ ...machine, absence_kind: 'not_present' }, machine).label).toBe('已识别')
    const conflict: ParsedField = { ...machine, value: null, status: 'conflict', absence_kind: 'not_present' }
    expect(fieldReview(conflict, conflict).label).toBe('候选冲突')
    const legacy: ParsedField = { ...machine, value: null, status: 'needs_review' }
    expect(fieldReview(legacy, legacy).label).toBe('待核实')
  })
})
