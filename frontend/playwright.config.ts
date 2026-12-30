import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './browser-tests',
  workers: 1,
  use: {
    baseURL: process.env.REPAIRFLOW_BROWSER_URL ?? 'http://localhost:5173',
    launchOptions: { executablePath: process.env.REPAIRFLOW_CHROMIUM },
  },
})
