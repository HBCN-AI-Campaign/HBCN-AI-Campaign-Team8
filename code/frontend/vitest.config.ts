import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  cacheDir: fileURLToPath(new URL('./.vite', import.meta.url)),
  plugins: [react()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { fs: { allow: [fileURLToPath(new URL('.', import.meta.url)), 'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/frontend/node_modules'] } },
  test: {
    deps: { optimizer: { web: { enabled: true, include: ['antd', '@ant-design/x'] } } },
    environment: 'jsdom',
    // Real Ant Design X components do CSS/layout work in jsdom; allow for slow CI.
    testTimeout: 60000,
    setupFiles: ['./tests/setup.ts'],
    include: ['./tests/**/*.test.ts', './tests/**/*.test.tsx'],
    restoreMocks: true,
  },
})
