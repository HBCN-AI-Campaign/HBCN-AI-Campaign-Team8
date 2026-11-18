// Only ordinary chat uses this deadline. Individual tools keep their own limits.
export const CHAT_TIMEOUT_MS = 3_600_000
export const CHAT_HEARTBEAT_MS = 15_000

export function chatTimeout(value?: string): number {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed >= 1_000 && parsed <= CHAT_TIMEOUT_MS
    ? parsed : CHAT_TIMEOUT_MS
}

export function chatDeadline(timeout: number) {
  let timer: ReturnType<typeof setTimeout>
  let expired = false
  const promise = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      expired = true
      reject(new Error('Agent run timed out'))
    }, timeout)
  })
  // Initialization can fail before anyone starts waiting on the deadline.
  promise.catch(() => undefined)
  return { promise, get expired() { return expired }, clear: () => clearTimeout(timer!) }
}
