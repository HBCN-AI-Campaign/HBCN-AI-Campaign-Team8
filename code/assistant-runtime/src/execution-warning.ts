const errorTypes = new Set([
  "provider.rate-limit", "provider.auth", "provider.quota", "provider.content-filter",
  "provider.transport", "provider.internal", "provider.invalid-output", "provider.invalid-request",
  "provider.unsupported-operation", "provider.no-route", "provider.unknown", "provider.timeout",
  "provider.error", "permission.rejected", "tool.execution", "unknown",
  "compaction.failed", "compaction.unavailable", "compaction.interrupted",
])
const interruptReasons = new Set(["user", "shutdown", "superseded", "inactivity"])

/** Only SDK enums, HTTP status and fixed reason labels cross the SSE boundary.
 * Provider messages/response bodies can echo credentials or complete business inputs.
 */
export function executionWarning(event: { type: string; data?: unknown }) {
  const data = event.data && typeof event.data === "object" ? event.data as Record<string, unknown> : {}
  if (event.type === "session.execution.interrupted") {
    return { message: "OpenCode agent run did not complete", error: {
      event: "session.execution.interrupted", type: "interrupted",
      reason: typeof data.reason === "string" && interruptReasons.has(data.reason) ? data.reason : "unknown",
    } }
  }
  const raw = data.error && typeof data.error === "object" ? data.error as Record<string, unknown> : {}
  const type = typeof raw.type === "string" && errorTypes.has(raw.type) ? raw.type : "unknown"
  const status = typeof raw.status === "number" && Number.isInteger(raw.status) && raw.status >= 100 && raw.status <= 599 ? raw.status : undefined
  const message = typeof raw.message === "string" ? raw.message.slice(0, 4096) : ""
  const reason = /context.{0,30}(length|window|limit)|maximum.{0,20}context|too many tokens/i.test(message)
    ? "context_limit"
    : /max.{0,10}(output|completion).{0,10}tokens|output.{0,20}token.{0,10}limit/i.test(message)
      ? "output_token_limit"
      : "details_withheld"
  return { message: "OpenCode agent run did not complete", error: {
    event: "session.execution.failed", type, ...(status === undefined ? {} : { status }), reason,
  } }
}
