import { expect, test } from 'bun:test'
import { readFileSync, writeFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { createExternalReceipts, prepareBusinessEvidence } from './business-evidence'
import { PUBLIC_FX_TOOL, readPublicFxReference } from './public-fx'

const source = readFileSync(new URL('./index.ts', import.meta.url), 'utf8')
const publicResponse = readFileSync(new URL('./fixtures/cfets-history-20261012.json', import.meta.url))
const transpiler = new Bun.Transpiler({ loader: 'ts' })
function fragment(start: string, end: string) {
  const first = source.indexOf(start), last = source.indexOf(end, first)
  if (first < 0 || last < 0) throw Error('Actual runtime fragment missing')
  return transpiler.transformSync(source.slice(first, last))
}

test('actual business permission and registered FX callback emit a source receipt for normal consumers', async () => {
  const requestID = 'a'.repeat(32)
  const payload = { task_id: null, task_version: 'synthetic-FX-chain', items: [{ id: 'R08S02' }] }
  const run = { mode: 'business', operation: 'rule_review', source_policy: 'auto',
    external_receipts: createExternalReceipts(requestID, payload) }
  const tools: any[] = []
  const requests: Array<{ url: string; method: string | undefined }> = []
  const constants = { PUBLIC_FX_TOOL, EVIDENCE_TOOL: 'read_authorized_evidence', RAG_TOOL: 'rag_search',
    PKULAW_SERVER: 'pkulaw-law-search', BUSINESS_RESULT_TOOL: 'submit_business_review_result' }
  const permissions = runInNewContext(fragment('const permissions =', 'function configured(')
    + '\n({permissions,businessPermissions})', constants)
  expect(permissions.permissions.some((row: any) => row.action === PUBLIC_FX_TOOL)).toBe(false)
  expect(permissions.businessPermissions.some((row: any) => row.action === PUBLIC_FX_TOOL && row.effect === 'allow')).toBe(true)
  const context = { ...constants, activeRuns: new Map([['synthetic-session', run]]),
    Plugin: { define: (definition: unknown) => definition }, resolve: (directory: string) => directory,
    businessResultSchema: {}, WORKSPACE_TOOL: 'file_workspace', workspaceInput: {},
    readPublicFxReference: (input: any, receipts: any, callID: string) => readPublicFxReference(input, receipts, callID,
      (async (url, options) => {
        requests.push({ url: String(url), method: options?.method })
        return new Response(publicResponse, { status: 200 })
      }) as typeof fetch) }
  const plugin = runInNewContext(fragment('function runtimePlugin(', 'function getHost()') + '\nruntimePlugin()', context)
  await plugin.setup({ location: { directory: 'synthetic-only' }, tool: {
    hook: async () => {}, transform: async (transform: any) => transform({ add: (tool: any) => tools.push(tool) }),
  } })
  const tool = tools.find(row => row.name === PUBLIC_FX_TOOL)
  expect(tool.options.permission).toBe(PUBLIC_FX_TOOL)
  expect(tool.input.required).toEqual(['business_date', 'source_currency', 'target_currency'])
  const reply = await tool.execute({ business_date: '2026-10-12', source_currency: 'CNY', target_currency: 'USD' },
    { sessionID: 'synthetic-session', id: 'synthetic-fx-runtime-call' })
  const result = JSON.parse(reply.content)
  expect(result.status).toBe('available')
  expect(result.quote).toMatchObject({ rate_date: '2026-10-12', base_currency: 'USD', quote_currency: 'CNY',
    base_units: '1', quote_units: '6.7313', rate_type: 'public_reference' })
  expect(result).not.toHaveProperty('amount')
  expect(result).not.toHaveProperty('raw_response_base64')
  expect(result.excerpt).toBe('CFETS人民币汇率中间价 2026-10-12：1 USD = 6.7313 CNY。公开中间价参考；非本笔银行适用价、主体对应或可用余额证明。')
  expect(result.excerpt).not.toContain('source_sha256')
  expect(requests).toEqual([{ url: 'https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew?startDate=2026-10-12&endDate=2026-10-12&currency=&pageNum=1&pageSize=10', method: 'GET' }])
  const receipt = run.external_receipts
  expect(receipt.sources).toHaveLength(1)
  expect(result.external_source_ref).toBe(receipt.sources[0]!.source_ref)
  expect(receipt.sources[0]).toMatchObject({ tool_name: PUBLIC_FX_TOOL, tool_call_id: 'synthetic-fx-runtime-call', page: null,
    source_type: 'cfets_public_reference', scope: 'public_fx' })
  expect(Buffer.from(receipt.lookups[0]!.raw_response_base64 as string, 'base64')).toEqual(publicResponse)
  const events: any[] = []
  runInNewContext(fragment('        const sendEvidenceTrace = () =>', '        const pump = async () =>')
    + '\nsendEvidenceTrace()', { input: run, controller: {}, modelID: 'deepseek-v4.1-flash',
    businessInputInfo: () => ({}), sendSse: (_: unknown, event: string, data: any) => events.push({ event, ...data }) })
  expect(events.at(-1).trace).toBe(receipt)
  const item = { id: 'R08S02', status: 'needs_review', confidence: 0.8,
    reason: 'Synthetic transport proof only: a public reference does not establish available balance.',
    reminder: 'Synthetic bank-pricing and identity scope remain separate.', risk_level: 'medium',
    risk_reason: 'Synthetic unresolved scope, not an observed business judgment.',
    evidence_refs: [{ external_source_ref: result.external_source_ref, page: null, text: result.excerpt }] }
  if (process.env.HBCN_PUBLIC_FX_RECEIPT) writeFileSync(process.env.HBCN_PUBLIC_FX_RECEIPT, JSON.stringify({
    synthetic: true, public_response_mode: 'frozen_live_response_offline_replay',
    request_id: requestID, payload, tool_result: result, events, item, requests,
  }, null, 2), { flag: 'wx' })
  await expect(tool.execute({ business_date: '2026-10-12', source_currency: 'CNY', target_currency: 'USD' },
    { sessionID: 'unknown-session', id: 'not-authorized' })).rejects.toThrow('业务审核上下文')
  expect(requests).toHaveLength(1)
})
