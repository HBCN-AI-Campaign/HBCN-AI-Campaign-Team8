import { describe, expect, test } from "bun:test"
import { compactionTrace } from "./compaction-trace"

const privateData = {
  sessionID: "PRIVATE_SESSION", reason: "auto", recent: "PRIVATE_PROMPT",
  text: "PRIVATE_SUMMARY", providerState: { secret: "PRIVATE_KEY" },
  providerContext: { messages: ["PRIVATE_CHECKPOINT"] },
}
const tokens = { input: 100, output: 20, reasoning: 3, cache: { read: 40, write: 0 } }

describe("public SDK compaction trace boundary", () => {
  test("reports started, delta and ended without any summary or checkpoint content", () => {
    expect(compactionTrace({ type: "session.compaction.started", data: privateData })).toEqual({ sdk_event: "session.compaction.started", source: "compaction", phase: "started", trigger: "auto" })
    expect(compactionTrace({ type: "session.compaction.delta", data: privateData })).toEqual({ sdk_event: "session.compaction.delta", source: "compaction", phase: "delta", event_count: 1 })
    const ended = compactionTrace({ type: "session.compaction.ended", data: { ...privateData, tokens, cost: 0 } })
    expect(ended).toEqual({ sdk_event: "session.compaction.ended", source: "compaction", phase: "completed", trigger: "auto", tokens })
    expect(JSON.stringify(ended)).not.toContain("PRIVATE_")
  })

  test("reports compaction failures and provider failures as fixed safe classifications", () => {
    for (const type of ["compaction.failed", "compaction.unavailable", "compaction.interrupted", "provider.invalid-request"]) {
      const failed = compactionTrace({ type: "session.compaction.failed", data: { ...privateData, error: { type, status: 400, message: "PRIVATE_PROMPT PRIVATE_KEY", response: { body: "PRIVATE_BODY" } }, tokens } })
      expect(failed).toMatchObject({ phase: "failed", error: { type, status: 400, reason: "details_withheld" }, tokens })
      expect(JSON.stringify(failed)).not.toContain("PRIVATE_")
    }
  })

  test("includes only compaction usage and finite nonnegative token fields", () => {
    expect(compactionTrace({ type: "session.usage.recorded", data: { ...privateData, source: "compaction", tokens } })).toEqual({ sdk_event: "session.usage.recorded", source: "compaction", phase: "usage", tokens })
    expect(compactionTrace({ type: "session.usage.recorded", data: { source: "title", tokens } })).toBeNull()
    expect(compactionTrace({ type: "session.tool.called", data: privateData })).toBeNull()
    expect(compactionTrace({ type: "session.compaction.ended", data: { reason: "PRIVATE_REASON", tokens: { input: NaN, output: -1, reasoning: "PRIVATE_KEY", cache: { read: Infinity, write: 2, extra: "PRIVATE_KEY" } } } })).toEqual({ sdk_event: "session.compaction.ended", source: "compaction", phase: "completed", trigger: "unknown", tokens: { cache: { write: 2 } } })
  })
})
