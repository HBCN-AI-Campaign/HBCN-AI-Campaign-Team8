import { fileURLToPath, URL } from 'node:url'
import { defineConfig, mergeConfig } from 'vitest/config'
import base from './vitest.config'

export default mergeConfig(base, defineConfig({
  cacheDir: fileURLToPath(new URL('../../docs/integration/evidence/interaction-targeted-20261102/vite-cache', import.meta.url)),
  test: {
    maxWorkers: 1,
    fileParallelism: false,
    pool: 'forks',
    poolOptions: { forks: {
      execArgv: ['--require', fileURLToPath(new URL('../../docs/integration/evidence/interaction-targeted-20261102/deny-network.cjs', import.meta.url))],
    } },
  },
}))
