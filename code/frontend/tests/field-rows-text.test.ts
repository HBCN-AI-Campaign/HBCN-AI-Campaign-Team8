import { describe, expect, it } from 'vitest'
import { fieldValueText, moneyText, rowsText } from '@/parsing/fieldRowsText'

/**
 * 这几个字段（授信段明细 / 法定借款人 / 逐授信附表条款 / 授信品种及组额度 / 借款人授信分配）
 * 落的是行数组。业务员核对的是"哪一家、哪个品种、多少钱、哪条原文"，
 * 所以呈现必须是清单，不能把行结构（含 block_ids、source_pages）直接摊出去。
 */
describe('授信函行字段的阅读版', () => {
  it('授信段明细按原件序号 (1)~(4) 排，子品种 2(a) 缩进接在 (2) 之下', () => {
    const value = [
      { printed_no: '1', name: 'Multiple Currency Revolving Loan Facility', facility_amount: '60000000.00', currency: 'USD' },
      { printed_no: '2', name: 'Clean Import Loan', facility_amount: '60000000.00', currency: 'USD' },
      { printed_no: '2(a)', name: 'Usance Letter of Credit', facility_amount: '60000000.00', currency: 'USD' },
      { printed_no: '3', name: 'Draft Acceptance', facility_amount: '60000000.00', currency: 'USD' },
    ]
    expect(rowsText('tranches', value)).toBe([
      '(1) Multiple Currency Revolving Loan Facility：USD 60,000,000.00',
      '(2) Clean Import Loan：USD 60,000,000.00',
      '    (a) Usance Letter of Credit：USD 60,000,000.00',
      '(3) Draft Acceptance：USD 60,000,000.00',
    ].join('\n'))
  })

  it('法定借款人写成"序号 英文名（原文简称）/ 中文名"，缺中文名不补', () => {
    const value = [
      { name: 'ABCD-CHINA HOLDING CORP.', short_name: 'ABCD China', name_local: 'ABCD（中国）投资有限公司' },
      { name: 'ABCD GUANGDONG AUTOMOTIVE STEEL CO., LT', name_local: 'ABCD广东汽车钢材有限公司' },
    ]
    expect(rowsText('borrowers', value)).toBe([
      '(1) ABCD-CHINA HOLDING CORP.（ABCD China） / ABCD（中国）投资有限公司',
      '(2) ABCD GUANGDONG AUTOMOTIVE STEEL CO., LT / ABCD广东汽车钢材有限公司',
    ].join('\n'))
  })

  it('借款人授信分配按品种归拢，写家数，不把共享额度加总', () => {
    const value = [
      { facility_name: 'Import Facilities', borrower_name: 'POS-Qingdao（青岛分行）', amount: '5000000.00', currency: 'USD' },
      { facility_name: 'Import Facilities', borrower_name: 'POS-Tianjin（天津分行）', amount: '5000000.00', currency: 'USD' },
      { facility_name: 'Draft Acceptance', borrower_name: 'POS-Qingdao（青岛分行）', amount: '2000000.00', currency: 'USD' },
    ]
    expect(rowsText('borrower_allocations', value)).toBe([
      'Import Facilities（2 家）',
      '    (1) POS-Qingdao（青岛分行）：USD 5,000,000.00',
      '    (2) POS-Tianjin（天津分行）：USD 5,000,000.00',
      'Draft Acceptance（1 家）',
      '    (1) POS-Qingdao（青岛分行）：USD 2,000,000.00',
    ].join('\n'))
  })

  it('借款人授信分配金额读坏的那行写"金额待核实"，不能看着像没给额度', () => {
    const value = [
      { facility_name: 'Import Facilities', borrower_name: 'POS-QD（青岛）', amount: '', currency: 'USD', amount_unreadable: true },
    ]
    expect(rowsText('borrower_allocations', value)).toBe([
      'Import Facilities（1 家）',
      '    (1) POS-QD（青岛）：金额待核实',
    ].join('\n'))
  })

  it('四个品种拼成的共享组名不整串铺开，先写组、再分行列品种', () => {
    const value = [{
      facility_name: 'Multiple Currency Revolving Loan Facility/ Import Facilities/ '
        + 'Facility for RMB Bank Acceptance Draft Acceptance/ Facility for RMB Bank Acceptance Draft Discounting',
      borrower_name: 'ABCD-CHINA HOLDING CORP.（ABCD China）',
      amount: '40000000.00',
      currency: 'USD',
    }]
    expect(rowsText('borrower_allocations', value)).toBe([
      '共享授信组（4 个品种，1 家）',
      '    · Multiple Currency Revolving Loan Facility',
      '    · Import Facilities',
      '    · Facility for RMB Bank Acceptance Draft Acceptance',
      '    · Facility for RMB Bank Acceptance Draft Discounting',
      '    (1) ABCD-CHINA HOLDING CORP.（ABCD China）：USD 40,000,000.00',
    ].join('\n'))
  })

  it('授信品种及组额度一行一个品种，合计额度照原文名称', () => {
    const value = [
      { facility_name: '合计授信额度', amount: '60000000', currency: 'USD' },
      { facility_name: 'Clean Import Loan', amount: '60000000', currency: 'USD' },
    ]
    expect(rowsText('facility_limits', value)).toBe([
      '合计授信额度：USD 60,000,000',
      'Clean Import Loan：USD 60,000,000',
    ].join('\n'))
  })

  it('逐授信附表条款上原文：标题一行、正文跟一行，不改写不摘译', () => {
    const value = [{
      facility_name: 'Clean Import Loan',
      clause_heading: 'Purpose',
      clause_text: 'The proceeds shall be applied solely towards the Borrower\u2019s working capital requirements.',
    }]
    expect(rowsText('facility_terms', value)).toBe([
      '1. 【Clean Import Loan】 Purpose',
      'The proceeds shall be applied solely towards the Borrower\u2019s working capital requirements.',
    ].join('\n'))
  })

  it('认不出的行按"字段名：内容"平铺，取证字段不外露', () => {
    const value = [{ facility_name: 'Import Facilities', amount: '5000000', source_pages: [28, 29], block_ids: ['p8b1'] }]
    const text = rowsText('some_new_rows', value)
    expect(text).toBe('(1) 授信品种或共享组：Import Facilities；金额：5000000')
    expect(text).not.toContain('source_pages')
    expect(text).not.toContain('block_ids')
  })

  it('旧版本落下的行（键名不同、带 segment）也能读成 (1)(2)', () => {
    const value = [
      { segment: '(1)', facility_name: 'Multiple Currency Revolving Loan Facility', amount: '60000000', currency: 'USD' },
      { segment: '(2)', facility_name: 'Clean Import Loan', amount: '60000000', currency: 'USD' },
    ]
    expect(rowsText('tranches', value)).toBe([
      '(1) Multiple Currency Revolving Loan Facility：USD 60,000,000',
      '(2) Clean Import Loan：USD 60,000,000',
    ].join('\n'))
  })

  it('金额只加千分位，不补零也不改精度', () => {
    expect(moneyText('60000000.00')).toBe('60,000,000.00')
    expect(moneyText('60000000')).toBe('60,000,000')
    expect(moneyText('1234.5')).toBe('1,234.5')
    expect(moneyText('待核实')).toBe('待核实')
  })

  it('空行数组与空值不显示成 [] 或 null', () => {
    expect(rowsText('tranches', [])).toBe('')
    expect(fieldValueText('tranches', null)).toBe('未识别')
    expect(fieldValueText('tranches', [])).toBe('未识别')
  })

  it('简单列表（可提用币种这类）照样显示，不当成没识别到', () => {
    expect(fieldValueText('allowed_currencies', ['CNY', 'USD'])).toBe('CNY / USD')
    expect(fieldValueText('allowed_currencies', ['USD'])).toBe('USD')
    // 全是空值的列表才算没识别到
    expect(fieldValueText('allowed_currencies', [null, ''])).toBe('未识别')
  })
})
