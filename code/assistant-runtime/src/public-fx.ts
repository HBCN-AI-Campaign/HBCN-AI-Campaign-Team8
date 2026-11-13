import { createHash } from 'node:crypto'
import type { ExternalReceipts } from './business-evidence'

export const PUBLIC_FX_TOOL = 'read_public_fx_reference'
const HISTORY_URL = 'https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew'
const SCOPE_NOTE = '公开中间价参考；非本笔银行适用价、主体对应或可用余额证明。'
export type PublicFxInput = { business_date: string; source_currency: string; target_currency: string }
type Quote = Record<string, string>
export type PublicFxResult = {
  status: 'available' | 'unavailable' | 'failed' | 'not_required'
  reason?: string
  quote?: Quote
  excerpt?: string
  source_url?: string
  source_sha256?: string
  requested_business_date?: string
  retrieved_at?: string
  external_source_ref?: string
  page?: null
  citation_note?: string
}

const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const positiveDecimal = (value: unknown): value is string =>
  typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value) && /[1-9]/.test(value)

function inputStatus(input: PublicFxInput): PublicFxResult | undefined {
  if (!input || typeof input.business_date !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(input.business_date)
      || !Number.isFinite(Date.parse(input.business_date + 'T00:00:00Z'))
      || new Date(input.business_date + 'T00:00:00Z').toISOString().slice(0, 10) !== input.business_date
      || ![input.source_currency, input.target_currency].every(value => typeof value === 'string' && /^[A-Z]{3}$/.test(value))) {
    return { status: 'failed', reason: 'invalid_input' }
  }
  if (input.source_currency === input.target_currency) return { status: 'not_required', reason: 'same_currency' }
  if (![input.source_currency, input.target_currency].includes('CNY')) return { status: 'unavailable', reason: 'unsupported_pair' }
}

export function publicFxHistoryURL(businessDate: string) {
  return HISTORY_URL + '?' + new URLSearchParams({ startDate: businessDate, endDate: businessDate,
    currency: '', pageNum: '1', pageSize: '10' }).toString()
}

/** Retain the published direction and decimal strings; never compute a money amount. */
export function normalizePublicFx(raw: Uint8Array, input: PublicFxInput, retrievedAt: string): PublicFxResult {
  const invalid = inputStatus(input)
  if (invalid) return invalid
  const provenance = { source_url: publicFxHistoryURL(input.business_date),
    source_sha256: createHash('sha256').update(raw).digest('hex'),
    requested_business_date: input.business_date, retrieved_at: retrievedAt }
  const failed = (): PublicFxResult => ({ ...provenance, status: 'failed', reason: 'invalid_source' })
  let body: unknown
  try { body = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw)) } catch { return failed() }
  if (!object(body) || !object(body.head) || String(body.head.rep_code) !== '200'
      || !object(body.data) || !Array.isArray(body.data.head) || !body.data.head.length
      || !body.data.head.every(value => typeof value === 'string') || !Array.isArray(body.records)) return failed()
  const matches = body.records.map((row, index) => ({ row, index }))
    .filter(({ row }) => object(row) && row.date === input.business_date)
  if (!matches.length) return { ...provenance, status: 'unavailable', reason: 'requested_date_unavailable' }
  if (matches.length !== 1) return failed()
  const selected = matches[0]!
  if (!object(selected.row) || !Array.isArray(selected.row.values)
      || selected.row.values.length !== body.data.head.length) return failed()
  const values = selected.row.values
  const pairs = body.data.head.flatMap((label, column) => {
    const match = /^(?:(\d+))?([A-Z]{3})\/([A-Z]{3})$/.exec(label as string)
    if (!match || match[2] === match[3] || ![match[2], match[3]].includes('CNY')) return []
    if (!([match[2], match[3]].includes(input.source_currency) && [match[2], match[3]].includes(input.target_currency))) return []
    return [{ source_pair: label as string, base_currency: match[2]!, quote_currency: match[3]!,
      base_units: match[1] || '1', quote_units: values[column], column }]
  })
  if (pairs.length !== 1) return { ...provenance, status: 'unavailable', reason: 'pair_unavailable_or_ambiguous' }
  const pair = pairs[0]!
  if (!positiveDecimal(pair.base_units) || !positiveDecimal(pair.quote_units)) return failed()
  const quote: Quote = { rate_type: 'public_reference', rate_date: input.business_date,
    requested_business_date: input.business_date, base_currency: pair.base_currency,
    quote_currency: pair.quote_currency, base_units: pair.base_units, quote_units: pair.quote_units,
    source_pair: pair.source_pair, source_sha256: provenance.source_sha256, retrieved_at: retrievedAt,
    source_locator: `records[${selected.index}].values[${pair.column}] with data.head[${pair.column}]`, scope_note: SCOPE_NOTE }
  const excerpt = `CFETS人民币汇率中间价 ${quote.rate_date}：${quote.base_units} ${quote.base_currency} = ${quote.quote_units} ${quote.quote_currency}。${SCOPE_NOTE}`
  return { ...provenance, status: 'available', quote, excerpt }
}

/** One fixed-source HTTP request. The existing trace retains the public response, including failures. */
export async function readPublicFxReference(input: PublicFxInput, receipts: ExternalReceipts | undefined,
  callID: string, fetcher: typeof fetch = fetch): Promise<PublicFxResult> {
  const invalid = inputStatus(input)
  if (invalid) {
    receipts?.lookups.push({ tool_name: PUBLIC_FX_TOOL, tool_call_id: callID,
      status: invalid.status === 'failed' ? 'failed' : 'completed', reason: invalid.reason, registered_count: 0 })
    return invalid
  }
  const sourceURL = publicFxHistoryURL(input.business_date)
  const lookup: Record<string, unknown> = { tool_name: PUBLIC_FX_TOOL, tool_call_id: callID,
    status: 'failed', requested_business_date: input.business_date,
    source_currency: input.source_currency, target_currency: input.target_currency,
    source_url: sourceURL, registered_count: 0 }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 25_000)
  try {
    const response = await fetcher(sourceURL, { method: 'GET', redirect: 'error',
      headers: { 'User-Agent': 'HBCN-Public-Reference/1.0', Referer: 'https://www.chinamoney.com.cn/chinese/bkccpr/' },
      signal: controller.signal })
    lookup.status_code = response.status
    const raw = new Uint8Array(await response.arrayBuffer())
    lookup.response_sha256 = createHash('sha256').update(raw).digest('hex')
    lookup.raw_response_base64 = Buffer.from(raw).toString('base64')
    const retrievedAt = new Date().toISOString()
    lookup.retrieved_at = retrievedAt
    if (!response.ok) {
      lookup.reason = 'http_error'
      return { status: 'failed', reason: 'http_error', source_url: sourceURL,
        source_sha256: lookup.response_sha256 as string, requested_business_date: input.business_date, retrieved_at: retrievedAt }
    }
    const result = normalizePublicFx(raw, input, retrievedAt)
    lookup.status = result.status === 'failed' ? 'failed' : 'completed'
    if (result.reason) lookup.reason = result.reason
    if (result.status === 'available' && receipts && callID) {
      const quote = result.quote!
      const excerpt = result.excerpt!
      const sourceRef = `EXT-${receipts.run_id}-${receipts.sources.length + 1}`
      receipts.sources.push({ source_ref: sourceRef, tool_name: PUBLIC_FX_TOOL, tool_call_id: callID,
        status: 'completed', scope: 'public_fx', source_type: 'cfets_public_reference',
        document_id: `cfets:${quote.rate_date}:${quote.source_pair}`,
        document: `CFETS人民币汇率中间价 ${quote.rate_date} ${quote.source_pair}`, page: null,
        excerpt, content_scope: 'excerpt', is_full_text: false, excerpt_start: 0,
        excerpt_end: Array.from(excerpt).length, range_unit: 'unicode_codepoints', truncated: false,
        text_sha256: createHash('sha256').update(excerpt, 'utf8').digest('hex'),
        source_url: sourceURL, reader_url: sourceURL, provider_metadata: quote })
      lookup.registered_count = 1
      result.external_source_ref = sourceRef
      result.page = null
    }
    result.citation_note = '仅引用本次external_source_ref、page=null及逐字excerpt；这是公开来源的结构化参考报价，不是客户原件或银行适用价。未取得时据实列缺口，其他独立审核继续。'
    return result
  } catch {
    lookup.reason = controller.signal.aborted ? 'request_timeout' : 'request_failed'
    return { status: 'failed', reason: lookup.reason as string, source_url: sourceURL, requested_business_date: input.business_date }
  } finally {
    clearTimeout(timer)
    receipts?.lookups.push(lookup)
  }
}
