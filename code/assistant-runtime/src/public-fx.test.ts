import { expect, test } from "bun:test"
import { readFileSync } from "node:fs"
import { createHash } from "node:crypto"
import { createExternalReceipts } from "./business-evidence"
import { normalizePublicFx, readPublicFxReference } from "./public-fx"

// Public CFETS response acquired in phase019; exact saved bytes, not a new HTTP request.
// Quote date 2026-10-12 differs from acquisition date; no historical publication time is inferred.
const frozen = new Uint8Array(readFileSync(new URL("./fixtures/cfets-history-20261012.json", import.meta.url)))
const frozenSHA = "2f7c3356720aab3bfabc6726f8dfbc9b20b06ab470fca0deb201c9a86a8b8b2b"
const retrievedAt = "2026-11-13T01:44:23.088480+08:00"
const input = { business_date: "2026-10-12", source_currency: "USD", target_currency: "CNY" }
const sha = (body: Uint8Array) => createHash("sha256").update(body).digest("hex")
const edit = (change: (value: any) => void) => {
  const value = JSON.parse(new TextDecoder().decode(frozen))
  change(value)
  return new TextEncoder().encode(JSON.stringify(value))
}
const normalize = (body: Uint8Array = frozen, request = input) => normalizePublicFx(body, request, retrievedAt)
const offlineFetcher = (body: Uint8Array, status = 200) => {
  const calls: { url: string; options: RequestInit | undefined }[] = []
  const fetcher = (async (url: string | URL | Request, options?: RequestInit) => {
    calls.push({ url: String(url), options })
    return new Response(body, { status })
  }) as typeof fetch
  return { calls, fetcher }
}

test("frozen official quote keeps exact date, source bytes and decimal strings", () => {
  expect(sha(frozen)).toBe(frozenSHA)
  const result = normalize()
  expect(result.status).toBe("available")
  expect(result.quote).toMatchObject({ rate_type: "public_reference", rate_date: "2026-10-12",
    requested_business_date: "2026-10-12", base_currency: "USD", quote_currency: "CNY",
    base_units: "1", quote_units: "6.7313", source_pair: "USD/CNY", source_sha256: frozenSHA,
    retrieved_at: retrievedAt })
  expect(JSON.stringify(result)).not.toContain('"amount"')
  expect(JSON.stringify(result)).not.toContain('"published_at":"2026-10-12')
})

test("reverse request returns the original quotation, never a rounded reciprocal", () => {
  const result = normalize(frozen, { ...input, source_currency: "CNY", target_currency: "USD" })
  expect(result.status).toBe("available")
  expect(result.quote).toMatchObject({ source_pair: "USD/CNY", base_currency: "USD", quote_currency: "CNY",
    base_units: "1", quote_units: "6.7313" })
})

test("100JPY unit and CNY/KRW direction remain as published", () => {
  expect(normalize(frozen, { ...input, source_currency: "JPY" }).quote).toMatchObject({
    source_pair: "100JPY/CNY", base_currency: "JPY", quote_currency: "CNY", base_units: "100", quote_units: "4.2506" })
  expect(normalize(frozen, { ...input, source_currency: "KRW" }).quote).toMatchObject({
    source_pair: "CNY/KRW", base_currency: "CNY", quote_currency: "KRW", base_units: "1", quote_units: "199.73" })
})

test("exact date is mandatory; another day's real rate is not a fallback", () => {
  const result = normalize(frozen, { ...input, business_date: "2026-10-13" })
  expect(result).toMatchObject({ status: "unavailable", reason: "requested_date_unavailable" })
  expect(result.quote).toBeUndefined()
  expect(normalize(edit(value => value.records = []))).toMatchObject({
    status: "unavailable", reason: "requested_date_unavailable" })
})

test("duplicate date and shifted columns fail rather than select an arbitrary record", () => {
  const duplicate = edit(value => value.records.push(structuredClone(value.records[0])))
  const shifted = edit(value => value.records[0].values.pop())
  for (const body of [duplicate, shifted]) {
    expect(normalize(body)).toMatchObject({ status: "failed", reason: "invalid_source" })
    expect(normalize(body).quote).toBeUndefined()
  }
})

test("duplicate target label or two opposing published quotations are ambiguous", () => {
  const duplicate = edit(value => {
    value.data.head.push("USD/CNY")
    value.records[0].values.push("6.7313")
  })
  const opposing = edit(value => {
    value.data.head.push("CNY/USD")
    value.records[0].values.push("0.14856")
  })
  for (const body of [duplicate, opposing]) {
    expect(normalize(body)).toMatchObject({ status: "unavailable", reason: "pair_unavailable_or_ambiguous" })
    expect(normalize(body).quote).toBeUndefined()
  }
})

test("a non-target bad quote does not remove the usable target; missing target stays unavailable", () => {
  const unrelated = edit(value => value.records[0].values[1] = "not-a-price")
  expect(normalize(unrelated).quote).toMatchObject({ source_pair: "USD/CNY", quote_units: "6.7313" })
  const missing = edit(value => {
    value.data.head.shift()
    value.records[0].values.shift()
  })
  expect(normalize(missing)).toMatchObject({ status: "unavailable", reason: "pair_unavailable_or_ambiguous" })
})

test("long decimal source prices are kept verbatim without binary floating-point conversion", () => {
  const exact = "6.731300000000000000000000000000000001"
  const result = normalize(edit(value => value.records[0].values[0] = exact))
  expect(result.quote?.quote_units).toBe(exact)
  expect(typeof result.quote?.quote_units).toBe("string")
})

test("malformed JSON and upstream business errors never produce a quote", () => {
  const bodies = [new TextEncoder().encode("{broken"), edit(value => value.head.rep_code = "500")]
  for (const body of bodies) {
    expect(normalize(body)).toMatchObject({ status: "failed", reason: "invalid_source" })
    expect(normalize(body).quote).toBeUndefined()
  }
})

test("non-positive prices and JSON numeric prices are not accepted as exact decimal source strings", () => {
  for (const value of ["0", "-6.7313", 6.7313]) {
    expect(normalize(edit(body => body.records[0].values[0] = value)))
      .toMatchObject({ status: "failed", reason: "invalid_source" })
  }
})

test("offline transport uses one exact-day official GET and registers a citable server source", async () => {
  const stub = offlineFetcher(frozen)
  const receipts = createExternalReceipts("synthetic-fx-request", { task_id: "synthetic-fx" })
  const result = await readPublicFxReference(input, receipts, "synthetic-fx-call", stub.fetcher)
  expect(result.status).toBe("available")
  expect(stub.calls).toHaveLength(1)
  const url = new URL(stub.calls[0].url)
  expect(url.protocol).toBe("https:")
  expect(url.hostname).toBe("www.chinamoney.com.cn")
  expect(url.searchParams.get("startDate")).toBe("2026-10-12")
  expect(url.searchParams.get("endDate")).toBe("2026-10-12")
  expect(stub.calls[0].options?.method ?? "GET").toBe("GET")
  expect(receipts.sources).toHaveLength(1)
  expect(receipts.lookups).toHaveLength(1)
  expect(receipts.lookups[0]).toMatchObject({ status: "completed" })
  expect(result.external_source_ref).toBeTruthy()
  expect(receipts.sources[0]).toMatchObject({ source_ref: result.external_source_ref,
    tool_call_id: "synthetic-fx-call", scope: "public_fx", source_type: "cfets_public_reference",
    provider_metadata: { source_sha256: frozenSHA, source_pair: "USD/CNY", base_units: "1", quote_units: "6.7313" } })
  expect(receipts.lookups[0]).toMatchObject({ response_sha256: frozenSHA,
    raw_response_base64: Buffer.from(frozen).toString("base64") })
  expect(result.page).toBeNull()
  expect(JSON.stringify(result)).not.toContain("raw_response_base64")
})

test("a failed transport is attempted once and cannot mint a source", async () => {
  let calls = 0
  const fetcher = (async () => { calls++; throw new Error("synthetic offline transport error") }) as unknown as typeof fetch
  const receipts = createExternalReceipts("synthetic-fx-transport-error", {})
  expect(await readPublicFxReference(input, receipts, "transport-error", fetcher))
    .toMatchObject({ status: "failed", reason: "request_failed" })
  expect(calls).toBe(1)
  expect(receipts.sources).toHaveLength(0)
  expect(receipts.lookups).toHaveLength(1)
  expect(receipts.lookups[0]).toMatchObject({ status: "failed", registered_count: 0 })
  expect(receipts.lookups[0]?.response_sha256).toBeUndefined()
})

test("HTTP failure keeps exact original error body and hash but registers no successful source", async () => {
  const body = new TextEncoder().encode('{"error":"synthetic service unavailable"}\r\n')
  const stub = offlineFetcher(body, 503)
  const receipts = createExternalReceipts("synthetic-fx-error", {})
  const result = await readPublicFxReference(input, receipts, "synthetic-fx-error-call", stub.fetcher)
  expect(result).toMatchObject({ status: "failed", reason: "http_error" })
  expect(stub.calls).toHaveLength(1)
  expect(receipts.sources).toHaveLength(0)
  expect(receipts.lookups[0]).toMatchObject({ status: "failed", status_code: 503, response_sha256: sha(body),
    raw_response_base64: Buffer.from(body).toString("base64") })
  expect(JSON.stringify(result)).not.toContain("raw_response_base64")
})

test("same currency, unsupported cross rates and invalid inputs never initiate HTTP", async () => {
  const stub = offlineFetcher(frozen)
  expect(await readPublicFxReference({ ...input, target_currency: "USD" }, undefined, "same", stub.fetcher))
    .toMatchObject({ status: "not_required" })
  expect(await readPublicFxReference({ ...input, target_currency: "JPY" }, undefined, "cross", stub.fetcher))
    .toMatchObject({ status: "unavailable", reason: "unsupported_pair" })
  expect(await readPublicFxReference({ ...input, business_date: "2026-02-30" }, undefined, "bad-date", stub.fetcher))
    .toMatchObject({ status: "failed", reason: "invalid_input" })
  expect(await readPublicFxReference({ ...input, source_currency: "USD?url=x" }, undefined, "bad-currency", stub.fetcher))
    .toMatchObject({ status: "failed", reason: "invalid_input" })
  expect(stub.calls).toHaveLength(0)
})
