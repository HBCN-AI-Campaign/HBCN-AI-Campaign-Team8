type Release = () => void
type Waiter = {
  resolve: (release: Release) => void
  reject: (reason: unknown) => void
  signal?: AbortSignal
  abort?: () => void
}

/** One runtime-wide pool. Waiting tasks take turns; each task keeps FIFO order. */
export class RunAdmission {
  private active = 0
  private queues = new Map<string, Waiter[]>()
  private lastGranted: string | undefined

  constructor(readonly capacity: number) {
    if (!Number.isInteger(capacity) || capacity < 1) throw new Error('Invalid run capacity')
  }

  get snapshot() {
    return { capacity: this.capacity, active: this.active,
      waiting: [...this.queues.values()].reduce((sum, queue) => sum + queue.length, 0),
      waiting_tasks: this.queues.size }
  }

  // Chat keeps its existing immediate busy response; it cannot jump queued work.
  tryAcquire(key: string): Release | undefined {
    if (this.active >= this.capacity || this.queues.size) return undefined
    return this.reserve(key)
  }

  acquire(key: string, signal?: AbortSignal): Promise<Release> {
    if (signal?.aborted) return Promise.reject(signal.reason ?? new Error('Request aborted'))
    const immediate = this.tryAcquire(key)
    if (immediate) return Promise.resolve(immediate)
    return new Promise((resolve, reject) => {
      const waiter: Waiter = { resolve, reject, signal }
      waiter.abort = () => {
        const queue = this.queues.get(key)
        if (!queue) return
        const index = queue.indexOf(waiter)
        if (index === -1) return
        queue.splice(index, 1)
        if (!queue.length) this.queues.delete(key)
        signal?.removeEventListener('abort', waiter.abort!)
        reject(signal?.reason ?? new Error('Request aborted'))
        this.drain()
      }
      const queue = this.queues.get(key) ?? []
      queue.push(waiter)
      this.queues.set(key, queue)
      signal?.addEventListener('abort', waiter.abort, { once: true })
      this.drain()
    })
  }

  private reserve(key: string): Release {
    this.active++
    this.lastGranted = key
    let released = false
    return () => {
      if (released) return
      released = true
      this.active--
      this.drain()
    }
  }

  private drain() {
    while (this.active < this.capacity && this.queues.size) {
      const keys = [...this.queues.keys()]
      const lastIndex = this.lastGranted === undefined ? -1 : keys.indexOf(this.lastGranted)
      const key = keys[(lastIndex + 1) % keys.length]
      const queue = this.queues.get(key)!
      const waiter = queue.shift()!
      if (!queue.length) this.queues.delete(key)
      waiter.signal?.removeEventListener('abort', waiter.abort!)
      if (waiter.signal?.aborted) {
        waiter.reject(waiter.signal.reason ?? new Error('Request aborted'))
        continue
      }
      waiter.resolve(this.reserve(key))
    }
  }
}
