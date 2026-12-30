import { expect, test, type Page } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'

async function signIn(page: Page, user: string) {
  await page.goto('/login')
  await page.getByLabel('Email').fill(user + '@repairflow.dev')
  await page.getByLabel('Password').fill('RepairFlow@123')
  await page.getByRole('button', { name: 'Sign in' }).click()
}
async function capture(p: Page, name: string) {
  await expect
    .poll(() => p.evaluate(() => document.documentElement.scrollWidth - innerWidth))
    .toBeLessThanOrEqual(0)
  if (process.env.REPAIRFLOW_EVIDENCE)
    await p.screenshot({ path: '../docs/evidence/after/' + name + '.png', fullPage: true })
  const scan = await new AxeBuilder({ page: p }).analyze()
  expect(scan.violations.map((x) => [x.id, x.nodes[0].target])).toEqual([])
}
test('washing machine booking, confirmation, dispatch, tracking and feedback', async ({
  page,
  browser,
  baseURL,
}) => {
  test.setTimeout(120000)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/register')
  await page.getByLabel('Full name').fill('Asha Test')
  await page.getByLabel('Email').fill('asha-' + Date.now() + '@repairflow.dev')
  await page.getByLabel('Password').fill('RepairFlow@123')
  await page.getByRole('button', { name: 'Create account' }).click()
  await page.getByRole('link', { name: 'Request repair' }).click()
  const btn = (name: string) => page.getByRole('button', { name, exact: true })
  await btn('Start conversation').click()
  const log = page.getByRole('log')
  async function send(text: string, reply: string) {
    await page.getByLabel('Customer response').fill(text)
    await btn('Send response').click()
    await expect(log).toContainText(reply)
  }
  await send('My washing machine is leaking water', 'service address')
  await capture(page, 'chat')
  await send('24 Park Street, Indiranagar, Bengaluru', 'Which date')
  await send('near Metro station', 'Which date')
  const day = new Date(Date.now() + 8 * 86400000).toLocaleDateString('sv-SE', { timeZone: 'Asia/Kolkata' })
  await page.getByLabel('Visit date').fill(day)
  await btn('Choose date').click()
  const slot = page.getByRole('button', { name: /^\d\d:00-\d\d:00$/ }).first()
  await slot.click()
  await expect(log).toContainText('Appliance: Washing machine')
  await expect(log).toContainText('Problem: My washing machine is leaking water')
  await expect(log).toContainText('Landmark: Metro station')
  await capture(page, 'review')
  await btn('Submit repair request').click()
  await page.getByRole('link', { name: /Open RF-/ }).click()
  await btn('Accept invitation').click()
  await expect(log).toContainText('Press 1')
  await capture(page, 'voice')
  await btn('1 · Confirm').click()
  await expect(log).toContainText('will you be home')
  await send('Yes, I will be home', 'is confirmed')
  const reference = (await page.locator('h2').first().innerText()).split(' · ')[1]
  const name = (
    await page
      .locator('dl')
      .getByText(/Ravi Kumar|Suresh Patel|Anjali Sharma/)
      .innerText()
  ).trim()
  const index = ['Ravi Kumar', 'Suresh Patel', 'Anjali Sharma'].indexOf(name) + 1
  const context = await browser.newContext({ baseURL, viewport: { width: 390, height: 844 } })
  const tech = await context.newPage()
  await signIn(tech, 'technician' + index)
  await tech.getByLabel('Search records').fill(reference)
  await tech.getByRole('button', { name: 'Job details' }).click()
  const dialog = tech.getByRole('dialog')
  await expect(dialog).toContainText('Metro station')
  await capture(tech, 'job')
  for (const [action, result] of [
    ['Acknowledge', 'acknowledged'],
    ['Start travel', 'on the way'],
    ['Mark arrived', 'arrived'],
    ['Start repair', 'in progress'],
    ['Complete repair', 'completed'],
  ]) {
    if (action === 'Complete repair')
      await tech.getByLabel('Repair notes').fill('Replaced inlet seal and tested')
    await dialog.getByRole('button', { name: action, exact: true }).click()
    await expect(dialog.locator('ol')).toContainText(result)
    await expect(page.locator('ol')).toContainText(result, { timeout: 12000 })
    if (action === 'Start travel') await capture(page, 'travel')
  }
  await page.getByLabel('Rate your repair').selectOption('5')
  await btn('Send feedback').click()
  await expect(page.getByText('Your rating · 5/5')).toBeVisible()
  await capture(page, 'completed')
  await tech.getByRole('button', { name: 'Close details' }).click()
  await tech.goto('/tech/notifications')
  await expect(tech.locator('main')).toContainText(reference)
  await capture(tech, 'notification-center')
  await context.close()
  const admin = await browser.newContext({ baseURL })
  const ops = await admin.newPage()
  await signIn(ops, 'admin')
  await ops.getByLabel('Schedule date').fill(day)
  await expect(ops.locator('main')).toContainText('completed')
  await ops.getByRole('link', { name: 'Calls & Chat' }).click()
  await ops.getByRole('button', { name: 'Inspect conversation' }).first().click()
  await expect(ops.getByRole('dialog')).toContainText('Saved conversation')
  await capture(ops, 'conversation-viewer')
  console.log({ reference, day, name })
  await admin.close()
})
