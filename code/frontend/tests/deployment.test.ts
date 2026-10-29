import { afterEach, describe, expect, it, vi } from 'vitest'

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules() })

describe('root and subpath deployment isolation', () => {
  it('keeps API, originals and storage inside /trial/ without double prefixes', async () => {
    vi.stubEnv('BASE_URL', '/trial/')
    const { appPath, authStorageKey } = await import('@/deployment')
    const { documentUrl } = await import('@/utils')
    const { originalUrl } = await import('@/parsing/original')
    expect(appPath('/api/tasks')).toBe('/trial/api/tasks')
    expect(appPath('/trial/api/tasks')).toBe('/trial/api/tasks')
    expect(appPath('https://example.com/source')).toBe('https://example.com/source')
    expect(appPath('//example.com/source')).toBe('//example.com/source')
    expect(documentUrl('uploads/batch/a b.pdf')).toBe('/trial/uploads/batch/a%20b.pdf')
    expect(() => documentUrl('a b.pdf')).toThrow('原件路径无效')
    expect(originalUrl('uploads/batch/a b.pdf')).toBe('/trial/uploads/batch/a%20b.pdf')
    expect(() => originalUrl('a b.pdf')).toThrow('原件路径无效')
    expect(authStorageKey('token')).toBe('team8-trial-token')
    const { http } = await import('@/api')
    expect(http.getUri({ url: '/api/tasks' })).toBe('/trial/api/tasks')
  })

  it('retains existing root URLs and root login storage', async () => {
    vi.stubEnv('BASE_URL', '/')
    const { appPath, authStorageKey } = await import('@/deployment')
    expect(appPath('/api/tasks')).toBe('/api/tasks')
    expect(authStorageKey('token')).toBe('token')
  })

  it('partitions saved parsing hints by deployment path as well as account', async () => {
    const token = `synthetic.${btoa(JSON.stringify({ sub: 'isolated-operator' }))}.signature`
    vi.stubEnv('BASE_URL', '/trial/')
    const trial = await import('@/parsing/runStorage')
    trial.rememberParseRun(token, 'a'.repeat(32))
    expect(trial.readParseRun(token)).toBe('a'.repeat(32))
    vi.resetModules()
    vi.stubEnv('BASE_URL', '/')
    const root = await import('@/parsing/runStorage')
    expect(root.readParseRun(token)).toBe('')
  })
})
