import { chromium } from '@playwright/test'
import { mkdir, rename } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

const output = fileURLToPath(new URL('../../docs/demo/refined/', import.meta.url))
const viewport = { width: 1440, height: 900 }
const baseURL = process.env.REPAIRFLOW_BROWSER_URL ?? 'http://localhost:5173'
await mkdir(output, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.REPAIRFLOW_CHROMIUM })
const context = await browser.newContext({
  baseURL,
  viewport,
  recordVideo: { dir: output, size: viewport },
})
const page = await context.newPage()
const video = page.video()
const recordedPath = await video.path()
const pause = seconds => new Promise(resolve => setTimeout(resolve, seconds * 1000))

try {
  await page.goto('/login')
  await page.getByLabel('Email').fill('admin@repairflow.dev')
  // Fill the seeded demo password before Playwright begins showing the dashboard.
  await page.getByLabel('Password').fill('RepairFlow@123')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByRole('heading', { name: 'Operations overview' }).waitFor()
  await page.getByText(/Scheduled visits/).waitFor()
  await page.screenshot({ path: `${output}/overview.png` })
  await pause(16)

  await page.getByRole('link', { name: 'Calls & Chat' }).click()
  const appointment = page.getByLabel('Appointment to simulate')
  const sample = appointment.locator('option', { hasText: 'RF-1011' })
  await sample.waitFor({ state: 'attached' })
  await appointment.selectOption({ label: await sample.textContent() })
  await page.getByRole('button', { name: 'Start simulated call' }).click()
  const log = page.getByRole('log', { name: 'Conversation' })
  await log.getByText(/Press 1/).waitFor()
  await page.getByRole('button', { name: '1 · Confirm', exact: true }).click()
  await log.getByText(/will you be home/).waitFor()
  await page.getByLabel('Customer response').fill('Yes, I will be home. My washing machine is leaking near the metro.')
  await page.getByRole('button', { name: 'Send response' }).click()
  await log.getByText(/already confirmed/).waitFor()
  await page.getByText('Execution events and extracted JSON').click()
  await page.screenshot({ path: `${output}/simulator.png` })
  await pause(25)

  await page.getByRole('link', { name: 'Appointments' }).click()
  await page.getByRole('heading', { name: 'Ravi Kumar' }).waitFor()
  await page.screenshot({ path: `${output}/schedule.png` })
  await pause(18)

  await page.getByRole('link', { name: 'Scenarios' }).click()
  for (const number of [5, 6, 7, 8]) {
    const heading = page.getByRole('heading', { name: new RegExp(`Case ${number} —`) })
    const card = heading.locator('..')
    await card.getByRole('button', { name: 'Run scenario' }).click()
    await card.getByText('Passed', { exact: true }).waitFor()
    await card.getByText('Actual result, execution path, and database evidence').click()
    await heading.scrollIntoViewIfNeeded()
    if (number === 7) await page.screenshot({ path: `${output}/scenario.png` })
    await pause(16)
  }
  await page.getByRole('link', { name: 'Escalations' }).click()
  await page.getByRole('heading', { name: 'Human handoffs' }).waitFor()
  await page.getByText('urgent', { exact: true }).first().waitFor()
  await pause(14)
  await page.getByRole('link', { name: 'Calls & Chat' }).click()
  await page.getByRole('button', { name: 'Inspect conversation' }).first().click()
  await page.getByText('MongoDB document and executed nodes').click()
  await pause(18)
} finally {
  await context.close()
  await browser.close()
}
await rename(recordedPath, `${output}/repairflow-demo.webm`)
