import { appendFile, mkdir, writeFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { join } from 'node:path'
import { BUSINESS_RESULT_TOOL } from './business-result'

export type BusinessToolDiagnosticContext = {
  request_id?: string; run_id?: string; session_id?: string
}

function privateContext(context?: BusinessToolDiagnosticContext) {
  const result: Record<string, string> = {}
  for (const key of ['request_id', 'run_id', 'session_id'] as const) {
    const value = context?.[key]
    if (typeof value === 'string') result[key] = value
  }
  return result
}

const fields = new Set(['items', 'id', 'status', 'reason', 'reminder', 'confidence',
  'evidence_refs', 'review_issue', 'risk_level', 'risk_reason', 'related_fields',
  'summary_issue_key', 'summary_issue_reason',
  'doc_id', 'field_key', 'subrule_results', 'seq', 'root'])
const errorTypes = new Set(['tool.execution', 'tool.input-json', 'tool.input-incomplete'])

/** SDK validation messages append the complete arguments. Never retain those
 * arguments, response bodies, received values, or unrecognized error text. */
export function businessToolDiagnostic(event: { data?: any }, name: string) {
  if (name !== BUSINESS_RESULT_TOOL) return null
  const error = event.data?.error
  const message = typeof error?.message === 'string' ? error.message : ''
  const header = message.split(/Arguments provided:|Input excerpt/i, 1)[0].slice(0, 8_000)
  const issues: Array<{ path: string; category: string }> = []
  if (header.startsWith(`Invalid arguments for tool "${BUSINESS_RESULT_TOOL}":`)) {
    for (const line of header.split(/\r?\n/)) {
      const match = /^- ([A-Za-z_][\w.\[\]]*): (.*)$/.exec(line)
      if (!match) continue
      const segments = match[1].replace(/\[(\d+)\]/g, '.$1').split('.')
      if (!segments.every(value => fields.has(value) || /^\d+$/.test(value))) continue
      const detail = match[2]
      const expected = /expected\s+(?:an?\s+)?(string|number|integer|boolean|array|object|null)\b/i.exec(detail)
      const category = /missing|required/i.test(detail) ? 'required'
        : expected ? `expected_${expected[1].toLowerCase()}`
          : /literal|enum|one of/i.test(detail) ? 'enum'
            : /length|minimum|maximum|greater|less|finite|between/i.test(detail) ? 'constraint'
              : 'schema_validation'
      issues.push({ path: match[1], category })
    }
  }
  return {
    tool: BUSINESS_RESULT_TOOL,
    type: errorTypes.has(error?.type) ? error.type as string : 'unknown',
    category: header.startsWith('Invalid arguments for tool ') ? 'schema_validation'
      : error?.type === 'tool.input-json' || error?.type === 'tool.input-incomplete'
        || /malformed|invalid json|incomplete|output.*length/i.test(header) ? 'invalid_tool_input'
        : 'tool_failure',
    executed: event.data?.executed === true,
    issues,
  }
}

/** Explicit private diagnostics only; failure to record must not affect a run. */
export async function recordBusinessToolFailure(event: { data?: any }, name: string, path?: string, context?: BusinessToolDiagnosticContext) {
  if (!path) return
  const diagnostic = businessToolDiagnostic(event, name)
  if (!diagnostic) return
  try {
    await appendFile(path, JSON.stringify({ at: new Date().toISOString(), ...diagnostic, ...privateContext(context),
      ...(typeof event.data?.id === 'string' ? { tool_call_id: event.data.id } : {}) }) + '\n')
  } catch { /* Optional diagnostics do not change execution or SSE. */ }
}

/** Only an explicitly configured private directory enables raw parameter
 * retention. Nothing here is returned over SSE or used to repair an answer. */
export function createBusinessToolInputCapture(directory?: string, context?: BusinessToolDiagnosticContext) {
  if (!directory) return null
  const inputs = new Map<string, string>()
  const correlation = privateContext(context)
  return {
    start(id: string, name: string) {
      if (name === BUSINESS_RESULT_TOOL) inputs.set(id, '')
    },
    delta(id: string, text: string) {
      if (inputs.has(id)) inputs.set(id, inputs.get(id)! + text)
    },
    end(id: string, text: string) {
      // The SDK publishes complete input here, including malformed JSON.
      // Replace streamed fragments so a future SDK emitting both cannot duplicate them.
      if (inputs.has(id)) inputs.set(id, text)
    },
    discard(id: string) { inputs.delete(id) },
    async failed(id: string) {
      const raw = inputs.get(id)
      inputs.delete(id)
      if (raw === undefined) return
      let parse: { valid: boolean; position?: number; category?: string } = { valid: true }
      try { JSON.parse(raw) } catch (error) {
        const message = error instanceof Error ? error.message : ''
        const position = /(?:position|at character|at offset)\s+(\d+)/i.exec(message)
        parse = { valid: false, ...(position ? { position: Number(position[1]) } : {}),
          category: /unterminated|unexpected end|end of.*input|EOF/i.test(message) ? 'incomplete_json'
            : /escape|unicode/i.test(message) ? 'invalid_escape'
              : /control character/i.test(message) ? 'control_character'
                : /unexpected|expected/i.test(message) ? 'invalid_json_syntax' : 'unknown_json_error' }
      }
      try {
        await mkdir(directory, { recursive: true })
        const basename = join(directory, randomUUID())
        await writeFile(basename + '.raw.private.txt', raw, { flag: 'wx' })
        await writeFile(basename + '.summary.private.json', JSON.stringify({
          at: new Date().toISOString(), tool: BUSINESS_RESULT_TOOL, chars: raw.length, parse,
          ...correlation, tool_call_id: id,
        }), { flag: 'wx' })
      } catch { /* Private diagnostics must never change a business result. */ }
    },
  }
}
