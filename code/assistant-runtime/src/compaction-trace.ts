import { executionWarning } from "./execution-warning"

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {}
}

function numbers(value: unknown, keys: string[]) {
  const source = record(value)
  return Object.fromEntries(keys.flatMap(key => {
    const number = source[key]
    return typeof number === "number" && Number.isFinite(number) && number >= 0 ? [[key, number]] : []
  }))
}

/** Public SDK lifecycle/usage only; never copy text, recent, checkpoints or raw errors. */
export function compactionTrace(event: { type: string; data?: unknown }): Record<string, unknown> | null {
  const phases: Record<string, string> = {
    "session.compaction.started": "started", "session.compaction.delta": "delta",
    "session.compaction.ended": "completed", "session.compaction.failed": "failed",
    "session.usage.recorded": "usage",
  }
  const phase = Object.hasOwn(phases, event.type) ? phases[event.type] : undefined
  const data = record(event.data)
  if (!phase || (phase === "usage" && data.source !== "compaction")) return null
  const trace: Record<string, unknown> = { sdk_event: event.type, source: "compaction", phase }
  if (phase === "delta") return { ...trace, event_count: 1 }
  if (phase !== "usage") trace.trigger = data.reason === "auto" || data.reason === "manual" ? data.reason : "unknown"
  if (phase === "failed") {
    const { event: _, ...error } = executionWarning({ type: "session.execution.failed", data: { error: data.error } }).error
    trace.error = error
  }
  const tokens: Record<string, unknown> = numbers(data.tokens, ["input", "output", "reasoning"])
  const cache = numbers(record(data.tokens).cache, ["read", "write"])
  if (Object.keys(cache).length) tokens.cache = cache
  // Ended/failed may repeat cumulative usage; usage events are not additive to them.
  if (Object.keys(tokens).length) trace.tokens = tokens
  return trace
}
