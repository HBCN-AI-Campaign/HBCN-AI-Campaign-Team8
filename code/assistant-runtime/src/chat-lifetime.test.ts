import { expect, test } from 'bun:test'
import { chatDeadline, chatTimeout, CHAT_HEARTBEAT_MS } from './chat-lifetime'

test('chat default/max is one hour; explicit short test budgets remain usable', () => {
  expect(chatTimeout()).toBe(3_600_000)
  expect(chatTimeout('3600000')).toBe(3_600_000)
  expect(chatTimeout('3600001')).toBe(3_600_000)
  expect(chatTimeout('1000')).toBe(1000)
  expect(CHAT_HEARTBEAT_MS).toBe(15_000)
})

test('one absolute clock survives legacy limits, expires at one hour, clears early completion', async () => {
  const originalSet = globalThis.setTimeout
  const originalClear = globalThis.clearTimeout
  let now = 0, sequence = 0
  const timers = new Map<number, { at: number; call: () => void }>()
  globalThis.setTimeout = ((call: () => void, delay: number) => {
    const id = ++sequence
    timers.set(id, { at: now + delay, call })
    return id
  }) as any
  globalThis.clearTimeout = ((id: number) => { timers.delete(id) }) as any
  const advance = (at: number) => {
    now = at
    for (const [id, timer] of timers) if (timer.at <= now) { timers.delete(id); timer.call() }
  }
  try {
    const run = chatDeadline(chatTimeout())
    let failure = ''
    run.promise.catch(error => { failure = error.message })
    for (const elapsed of [45_000, 240_000, 255_000, 360_000, 900_000, 3_599_999]) {
      advance(elapsed)
      await Promise.resolve()
      expect(run.expired).toBe(false)
      expect(failure).toBe('')
    }
    advance(3_600_000)
    await Promise.resolve()
    expect(run.expired).toBe(true)
    expect(failure).toBe('Agent run timed out')
    const early = chatDeadline(chatTimeout())
    early.clear()
    advance(7_200_000)
    expect(early.expired).toBe(false)
    expect(timers.size).toBe(0)
  } finally {
    globalThis.setTimeout = originalSet
    globalThis.clearTimeout = originalClear
  }
})
