import { describe, expect, it } from 'vitest'
import { fmt } from '@/utils'

describe('金额展示精度', () => {
  it('完整展示大额分位和原始小数，不经过Number或隐藏额外小数', () => {
    expect(fmt('90071992547409.93')).toBe('90,071,992,547,409.93')
    expect(fmt('9999999999999999.99')).toBe('9,999,999,999,999,999.99')
    expect(fmt('0.01')).toBe('0.01')
    expect(fmt(12000000)).toBe('12,000,000.00')
    expect(fmt('100.001')).toBe('100.001')
    expect(fmt('待核实')).toBe('待核实')
  })
})
