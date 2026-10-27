import { describe, expect, test } from "bun:test"
import { executionWarning } from "./execution-warning"

describe("SDK execution warning boundary", () => {
  test("retains failed event type/status without forwarding provider input or credentials", () => {
    const warning = executionWarning({ type: "session.execution.failed", data: { error: {
      type: "provider.invalid-request", status: 400,
      message: "Maximum context length exceeded; Authorization: Bearer synthetic-secret; input=PRIVATE_DOCUMENT",
      response: { body: "PRIVATE_DOCUMENT synthetic-secret" },
    }, sessionID: "private-session" } })
    expect(warning).toEqual({ message: "OpenCode agent run did not complete", error: {
      event: "session.execution.failed", type: "provider.invalid-request", status: 400, reason: "context_limit",
    } })
    expect(JSON.stringify(warning)).not.toMatch(/synthetic-secret|PRIVATE_DOCUMENT|private-session/)
  })

  test("distinguishes all SDK interruption reasons from provider failure", () => {
    for (const reason of ["user", "shutdown", "superseded", "inactivity"]) {
      expect(executionWarning({ type: "session.execution.interrupted", data: { reason } }).error)
        .toEqual({ event: "session.execution.interrupted", type: "interrupted", reason })
    }
    expect(executionWarning({ type: "session.execution.interrupted", data: { reason: "PRIVATE_DOCUMENT" } }).error.reason).toBe("unknown")
  })

  test("does not echo unknown fields, malformed codes or arbitrary error text", () => {
    const warning = executionWarning({ type: "session.execution.failed", data: { error: {
      type: "secret-value", status: "400 secret-value", message: "raw private input", code: "secret-value",
    } } })
    expect(warning.error).toEqual({ event: "session.execution.failed", type: "unknown", reason: "details_withheld" })
    expect(executionWarning({ type: "session.execution.failed" }).error).toEqual(warning.error)
    expect(executionWarning({ type: "session.execution.failed", data: { error: { type: "provider.invalid-request", message: "max_output_tokens exceeds limit" } } }).error.reason).toBe("output_token_limit")
  })
})
