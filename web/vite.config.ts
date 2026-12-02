/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 开发期代理：前端 5173 → 后端 8900，天然无 CORS（设计 §4）
export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // 绑 0.0.0.0 + ::——127.0.0.1 和 localhost 都能访问（默认只绑 ::1，IPv4 拒连）
    proxy: {
      '/api': 'http://127.0.0.1:8900',
      '/health': 'http://127.0.0.1:8900',
    },
  },
  test: {
    environment: 'node',
  },
})
