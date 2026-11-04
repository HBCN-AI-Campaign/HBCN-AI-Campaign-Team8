import { fileURLToPath, URL } from 'node:url'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  cacheDir: join(tmpdir(), 'hbcn-rule-settings-vitest-20261103'),
  resolve: { alias: [
    { find: /^antd$/, replacement: fileURLToPath(new URL('./rule-settings-antd.ts', import.meta.url)) },
    { find: '@', replacement: fileURLToPath(new URL('../src', import.meta.url)) },
  ] },
  test: {
    environment: 'jsdom', setupFiles: ['./tests/setup.ts'],
    include: ['./tests/rule-settings.test.tsx', './tests/rule-settings-api.test.ts'],
    maxWorkers: 1, fileParallelism: false, pool: 'forks', testTimeout: 60000,
    deps: { optimizer: { web: { enabled: false } } },
  },
})
