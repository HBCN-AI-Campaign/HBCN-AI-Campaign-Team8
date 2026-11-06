import { describe, expect, test } from 'bun:test'
import { RunAdmission } from './run-admission'

describe('shared run admission', () => {
  test('capacity is configurable and queued work resumes on release', async () => {
    for (const capacity of [1, 4, 8, 12]) {
      const pool = new RunAdmission(capacity)
      const active = await Promise.all(Array.from({ length: capacity }, (_, i) => pool.acquire(`T${i}`)))
      let started = false
      const pending = pool.acquire('next').then(release => { started = true; return release })
      await Promise.resolve()
      expect(started).toBe(false)
      expect(pool.snapshot.waiting).toBe(1)
      expect(pool.tryAcquire('chat')).toBeUndefined()
      active[0]()
      const release = await pending
      expect(started).toBe(true)
      expect(pool.snapshot.active).toBe(capacity)
      for (const end of active) end()
      release()
      release() // Idempotent even if setup catch and stream cleanup both run.
      expect(pool.snapshot).toEqual({ capacity, active: 0, waiting: 0, waiting_tasks: 0 })
    }
  })

  test('tasks take turns without changing FIFO order within each task', async () => {
    const pool = new RunAdmission(1)
    const first = await pool.acquire('A')
    const starts: string[] = []
    const request = (key: string, id: string) => pool.acquire(key).then(release => {
      starts.push(id)
      release()
    })
    const pending = [request('A', 'A1'), request('A', 'A2'), request('B', 'B1'), request('B', 'B2')]
    first()
    await Promise.all(pending)
    expect(starts).toEqual(['B1', 'A1', 'B2', 'A2'])
    expect(pool.snapshot.active).toBe(0)
  })

  test('queued cancellation never receives a slot or leaves a waiter', async () => {
    const pool = new RunAdmission(1)
    const first = await pool.acquire('A')
    const abort = new AbortController()
    const cancelled = pool.acquire('B', abort.signal).then(() => 'unexpected admission',
      error => error.message)
    const next = pool.acquire('C')
    abort.abort(new Error('cancel queued'))
    expect(await cancelled).toBe('cancel queued')
    expect(pool.snapshot.waiting).toBe(1)
    first()
    const release = await next
    release()
    expect(pool.snapshot.active).toBe(0)
    expect(pool.snapshot.waiting).toBe(0)
    await expect(pool.acquire('D', abort.signal)).rejects.toThrow('cancel queued')
  })

  test('failed task releases capacity in finally so another task continues', async () => {
    const pool = new RunAdmission(1)
    const release = await pool.acquire('failed')
    const pending = pool.acquire('next')
    try { throw new Error('setup failed') } catch { /* request handler reports failure */ }
    finally { release() }
    const finish = await pending
    expect(pool.snapshot.active).toBe(1)
    finish()
    expect(pool.snapshot.active).toBe(0)
  })
})
