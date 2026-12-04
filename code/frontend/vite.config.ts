import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'HBCN_')
  const apiTarget = process.env.HBCN_API_TARGET || env.HBCN_API_TARGET || 'http://127.0.0.1:8000'
  return {
  cacheDir: fileURLToPath(new URL('./.vite', import.meta.url)),
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    fs: { allow: [fileURLToPath(new URL('.', import.meta.url)), 'E:/2026_AgentStudy/HBCN-AI-Campaign-Team8/code/frontend/node_modules'] },
    port: 5173,
    proxy: {
      // 前端 /api 代理到 FastAPI，避免跨域
      // 解析一份 45 页材料可能耗时数分钟，代理必须给出足够长的超时，
      // 否则浏览器会收到 500（socket hang up）而误判成后端错误。
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        timeout: 900000,
        proxyTimeout: 900000,
      },
      // 样本 PDF 原件（供「定位原文」预览）
      '/pdf': {
        target: apiTarget,
        changeOrigin: true,
        timeout: 900000,
        proxyTimeout: 900000,
      },
      // 经办人上传的真实 PDF（落盘后按批次目录预览）
      '/uploads': {
        target: apiTarget,
        changeOrigin: true,
        timeout: 900000,
        proxyTimeout: 900000,
      },
    },
  },
  }
})
