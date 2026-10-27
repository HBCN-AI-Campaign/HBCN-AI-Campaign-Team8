import Ajv2020 from 'ajv/dist/2020.js'
import manifest from '../schemas.json'

export const PROTOCOL = 1
export const ASSISTANT_PROTOCOL = 2
export const MAX_BODY = 250_000
export const MAX_RESULT = 24_000
export const STAGES = ['plan', 'assessment', 'draft', 'verification'] as const
export type Stage = typeof STAGES[number]
export type Evidence = { type: string; id: string; text: string; source: string; page?: number | null }
export type RunInput = {
  assistant_protocol: 2; machine_protocol: 1; stage: Stage; schema_sha256: string
  message: string; instructions: string
  conversation: Array<{ role: 'user' | 'assistant'; content: string }>
  evidence: Evidence[]
}
const ajv = new Ajv2020({ strict: true, allErrors: false, coerceTypes: false, useDefaults: false, removeAdditional: false })
const validators = Object.fromEntries(STAGES.map(stage => [stage, ajv.compile(manifest.stages[stage].schema)]))
export const schemaHashes = Object.fromEntries(STAGES.map(stage => [stage, manifest.stages[stage].sha256]))
export const toolName = (stage: Stage) => `submit_rag_${stage}`
export const stageSchema = (stage: Stage) => manifest.stages[stage].schema
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)
const only = (v: Record<string, unknown>, keys: string[]) => Object.keys(v).every(k => keys.includes(k))
const text = (v: unknown, max: number): v is string => typeof v === 'string' && v.length <= max

export function parseRun(value: unknown): RunInput | null {
  if (!record(value) || !only(value, ['assistant_protocol', 'machine_protocol', 'stage', 'schema_sha256', 'message', 'instructions', 'conversation', 'evidence'])) return null
  const v = value
  if (v.assistant_protocol !== 2 || v.machine_protocol !== 1 || !STAGES.includes(v.stage as Stage)) return null
  if (v.schema_sha256 !== schemaHashes[v.stage as Stage]) return null
  if (!text(v.message, 8_000) || !v.message.trim() || !text(v.instructions, 24_000)) return null
  if (!Array.isArray(v.conversation) || v.conversation.length > 12 || !v.conversation.every(item =>
    record(item) && only(item, ['role', 'content']) && ['user', 'assistant'].includes(item.role as string) && text(item.content, 4_000))) return null
  if (!Array.isArray(v.evidence) || v.evidence.length > 20 || !v.evidence.every((item, index) =>
    record(item) && only(item, ['type', 'id', 'text', 'source', 'page']) && item.type === 'rag' && item.id === String(index + 1)
      && text(item.text, 4_000) && text(item.source, 500)
      && (item.page === undefined || item.page === null || (Number.isInteger(item.page) && (item.page as number) >= 0)))) return null
  return value as RunInput
}

export function validResult(stage: Stage, value: unknown): value is Record<string, unknown> {
  if (!record(value)) return false
  try { return JSON.stringify(value).length <= MAX_RESULT && validators[stage]!(value) }
  catch { return false }
}

// Preserve the original candidate. SDK schema decoding must not discard extra fields
// before Python has a chance to reject them. Ajv performs the strict schema check.
export function toolSchema(stage: Stage) {
  return { '~standard': {
    version: 1 as const, vendor: 'hbcn-rag-ajv',
    validate: (value: unknown) => validResult(stage, value) ? { value } : { issues: [{ message: 'Invalid RAG stage structure' }] },
    jsonSchema: { input: () => manifest.stages[stage].schema, output: () => manifest.stages[stage].schema },
  } }
}

export type ErrorCode = 'runtime_timeout' | 'execution_incomplete' | 'runtime_request_failed' | 'invalid_structured_result'
export class StageError extends Error {
  constructor(readonly code: ErrorCode) { super(code) }
}

export async function readBody(request: Request, signal?: AbortSignal): Promise<unknown> {
  const reader = request.body?.getReader()
  if (!reader) throw new StageError('invalid_structured_result')
  let size = 0
  const parts: Uint8Array[] = []
  const cancel = () => { void reader.cancel().catch(() => undefined) }
  signal?.addEventListener('abort', cancel, { once: true })
  try {
    if (signal?.aborted) throw new StageError('execution_incomplete')
    for (;;) {
      const item = await reader.read()
      if (item.done) break
      size += item.value.byteLength
      if (size > MAX_BODY) { await reader.cancel(); throw new RangeError('Request too large') }
      parts.push(item.value)
    }
  } finally { signal?.removeEventListener('abort', cancel); reader.releaseLock() }
  if (signal?.aborted) throw new StageError('execution_incomplete')
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const part of parts) { bytes.set(part, offset); offset += part.byteLength }
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes))
}
