/**
 * 行字段的"阅读版"：业务员核对的是"哪一家、哪个品种、多少钱、哪条原文"，
 * 不是 `[{"facility_name":"...","source_pages":[28,29]}]` 这种内部结构。
 *
 * 只换呈现、不动值：支持的编辑仍走 FieldRowsEditor 的表格，
 * 提交仍提交原来的行数组，规则引擎读到的还是同一份 value。
 * 无法归类的行仅展示实际值；已知字段用中文标题，不把内部键名或 JSON 丢给业务员。
 */
import { rowLabels } from './FieldRowsEditor'

export type RowValue = Record<string, unknown>

const str = (value: unknown): string => (value == null || typeof value === 'object' ? '' : String(value).trim())

const pick = (row: RowValue, ...keys: string[]): unknown => {
  for (const key of keys) {
    const value = row[key]
    if (value !== undefined && value !== null && value !== '') return value
  }
  return undefined
}

/** 千分位只加在原件已有的数字上：不补小数、不改精度、不去掉原文的位数。 */
export function moneyText(amount: unknown): string {
  const text = str(amount)
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text)
  if (!match) return text
  const [, sign, integer, decimals] = match
  return `${sign}${integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}${decimals ? `.${decimals}` : ''}`
}

const amountText = (currency: unknown, amount: unknown): string => {
  const value = moneyText(amount)
  // 只有币种没有金额时不算"有金额"，交给调用方写"待核实"，别显示成"USD"。
  if (!value) return ''
  const code = str(currency)
  return code ? `${code} ${value}` : value
}

/** 「英文名（原文简称） / 中文法定名称」，缺哪截省哪截。 */
const borrowerLabel = (row: RowValue): string => {
  const name = str(pick(row, 'name', 'borrower_name', 'borrower'))
  const short = str(row.short_name)
  const local = str(row.name_local)
  const head = short && name ? `${name}（${short}）` : name
  if (head && local) return `${head} / ${local}`
  return head || local
}

/** 原件序号 "2(a)" / "(2)(a)" / "(1)" / "3" 统一成 "主号 + 子项"，子项缩进。 */
function printedNumber(value: unknown): { main: string; sub: string } {
  const printed = str(value)
  const paired = /^[(（]\s*(\d+)\s*[)）]\s*[(（]\s*([a-zA-Z])\s*[)）]$/.exec(printed)
  if (paired) return { main: paired[1], sub: paired[2].toLowerCase() }
  const nested = /^(\d+)\s*[(（]\s*([a-zA-Z])\s*[)）]$/.exec(printed)
  if (nested) return { main: nested[1], sub: nested[2].toLowerCase() }
  const bare = /^[(（]?\s*(\d+)\s*[)）]?$/.exec(printed)
  if (bare) return { main: bare[1], sub: '' }
  return { main: '', sub: '' }
}

function trancheLines(rows: RowValue[]): string[] {
  const lines: string[] = []
  rows.forEach((row, index) => {
    const number = printedNumber(pick(row, 'printed_no', 'segment', 'line_no'))
    const label = str(pick(row, 'name', 'facility', 'facility_name'))
    const amount = amountText(row.currency, pick(row, 'facility_amount', 'amount'))
    const head = amount ? [label, amount].filter(Boolean).join('：') : label
    if (!head) return
    if (number.sub) lines.push(`    (${number.sub}) ${head}`)
    else if (number.main) lines.push(`(${number.main}) ${head}`)
    else lines.push(`(${index + 1}) ${head}`)
  })
  return lines
}

function borrowerLines(rows: RowValue[]): string[] {
  return rows
    .map((row, index) => ({ label: borrowerLabel(row), index }))
    .filter(({ label }) => label)
    .map(({ label, index }) => `(${index + 1}) ${label}`)
}

function limitLines(rows: RowValue[]): string[] {
  return rows
    .map(row => {
      const name = str(pick(row, 'facility_name', 'name'))
      const amount = amountText(row.currency, pick(row, 'amount', 'facility_amount'))
      return amount ? [name, amount].filter(Boolean).join('：') : name
    })
    .filter(Boolean)
}

/** 分配表按品种归拢：一行品种带家数，下面逐家列金额，不把共享额度加总。 */
function allocationLines(rows: RowValue[]): string[] {
  const groups = new Map<string, RowValue[]>()
  for (const row of rows) {
    const facility = str(pick(row, 'facility_name', 'name')) || '未标注品种'
    groups.set(facility, [...(groups.get(facility) ?? []), row])
  }
  const lines: string[] = []
  for (const [facility, items] of groups) {
    // 共享组把几个品种拼成一个组名（"A/ B/ C/ D"），原样铺出来在窄列里没法看。
    const parts = facility.split(/\s*\/\s*/).filter(Boolean)
    if (parts.length > 1 && facility.length > 32) {
      lines.push(`共享授信组（${parts.length} 个品种，${items.length} 家）`)
      parts.forEach(part => lines.push(`    · ${part}`))
    } else {
      lines.push(`${facility}（${items.length} 家）`)
    }
    items.forEach((row, index) => {
      const who = str(pick(row, 'borrower_name', 'borrower_short', 'borrower')) || '未标注借款人'
      const amount = amountText(row.currency, row.amount)
      // 这一行本来该有金额，读不出来就写"待核实"，不能看着像没给额度。
      const tail = amount || '金额待核实'
      lines.push(`    (${index + 1}) ${who}：${tail}`)
    })
  }
  return lines
}

/** 条款直接上原文：标题一行、正文跟一行，不改写、不摘译。 */
function termLines(rows: RowValue[]): string[] {
  const lines: string[] = []
  rows.forEach((row, index) => {
    const facility = str(pick(row, 'facility_name', 'name'))
    const heading = str(pick(row, 'clause_heading', 'heading'))
    const body = str(pick(row, 'clause_text', 'text'))
    if (!facility && !heading && !body) return
    const title = [facility ? `【${facility}】` : '', heading].filter(Boolean).join(' ')
    lines.push(`${index + 1}. ${title}`)
    if (body) lines.push(body)
  })
  return lines
}

/** 兜底：用已有中文标题呈现标量值，未知键不直接作为业务标题。 */
const HIDDEN = new Set(['block_ids', 'raw_values', 'cell_sources', 'source_pages', '__uiRowKey'])
function genericLines(rows: RowValue[]): string[] {
  return rows.map((row, index) => {
    const cells = Object.entries(row)
      .filter(([key, value]) => !HIDDEN.has(key) && value != null && value !== '' && typeof value !== 'object')
      .map(([key, value]) => rowLabels[key] ? `${rowLabels[key]}：${str(value)}` : str(value))
    return cells.length ? `(${index + 1}) ${cells.join('；')}` : `(${index + 1}) 复杂字段（展开详情查看）`
  })
}

const RENDERERS: Record<string, (rows: RowValue[]) => string[]> = {
  tranches: trancheLines,
  borrowers: borrowerLines,
  facility_limits: limitLines,
  borrower_allocations: allocationLines,
  facility_terms: termLines,
}

/**
 * 给业务员看的文本。`key` 为空或行结构认不出时退回平铺写法，
 * 所以旧版本落下的行（键名不同、带 source_pages）也能读。
 */
export function rowsText(key: string | undefined, value: unknown): string {
  const rows = Array.isArray(value)
    ? value.filter((row): row is RowValue => typeof row === 'object' && row !== null && !Array.isArray(row))
    : []
  if (!rows.length) return typeof value === 'string' ? value : ''
  const renderer = key ? RENDERERS[key] : undefined
  const lines = renderer ? renderer(rows) : genericLines(rows)
  return (lines.length ? lines : genericLines(rows)).join('\n')
}

/** 一个字段该显示成什么：行字段走阅读版，其余照旧。 */
export function fieldValueText(fieldKey: string | undefined, value: unknown): string {
  if (value == null || value === '') return '未识别'
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value)) {
    const rows = rowsText(fieldKey, value)
    if (rows) return rows
    // 简单列表（「可提用币种」这类一行一个值的）没有行结构，别当成没识别到。
    // 空串不算值：`[null, '']` 是「没读到」，不是「读到了两个空币种」。
    const plain = value
      .filter((item) => item != null && item !== '' && typeof item !== 'object')
      .map(item => String(item).trim())
      .filter(Boolean)
    if (plain.length) return plain.join(' / ')
    return '未识别'
  }
  return genericLines([value as RowValue]).join('\n')
}
