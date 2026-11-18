// Isolated child-process SDK substitute: no network or paid model calls.
import { mock } from 'bun:test'
const timeout = globalThis.setTimeout
const interval = globalThis.setInterval
globalThis.setTimeout = ((fn: any, ms: number, ...args: any[]) => timeout(fn, ms === 3_600_000 ? 1500 : ms, ...args)) as any
globalThis.setInterval = ((fn: any, ms: number, ...args: any[]) => interval(fn, ms === 15_000 ? 100 : ms, ...args)) as any
let serial = 0
let pending: ((event: any) => void) | undefined
const mark = (kind: string, id: string) => console.log(`FIXTURE ${kind} ${id}`)
const host = {
  mcp: { add: async () => {}, list: async () => ({ data: [{ name: 'pkulaw-law-search', status: { status: 'disabled' } }] }) },
  sessions: {
    create: async () => ({ id: `mock-${++serial}` }),
    prompt: async ({ sessionID, text }: any) => {
      if (text.includes('FAST_RESULT')) pending?.({ done: false, value: { type: 'session.execution.succeeded', data: { sessionID } } })
      else await new Promise(() => {})
    },
    interrupt: async ({ sessionID }: any) => mark('interrupt', sessionID),
    remove: async ({ sessionID }: any) => mark('remove', sessionID),
  },
  events: { subscribe: ({ signal }: any) => ({ [Symbol.asyncIterator]() { return {
    next: () => new Promise(resolve => {
      pending = resolve
      signal.addEventListener('abort', () => resolve({ done: true }), { once: true })
    }),
    return: async () => ({ done: true }),
  } } }) },
  message: { list: async () => ({ data: [{ type: 'assistant', finish: 'stop', content: [{ type: 'text', text: 'Offline quick answer.' }] }] }) },
  close: async () => {},
}
mock.module('@opencode/plugin', () => ({ Plugin: { define: (definition: unknown) => definition } }))
mock.module('@opencode/sdk', () => ({ OpenCode: { create: async () => host } }))
