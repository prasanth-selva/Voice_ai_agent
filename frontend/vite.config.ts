import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: { '/api': process.env.REPAIRFLOW_API_TARGET ?? 'http://127.0.0.1:8000' },
  },
  preview: {
    port: 4173,
    strictPort: true,
  },
})

