import { expect } from "@playwright/test"
import { test } from "./signed-in"

// A 1280 × 1024 viewport at 400% browser zoom exposes 320 × 256 CSS pixels.
test.use({ viewport: { width: 320, height: 256 } })
for (const path of ["/settings", "/privacy", "/terms"]) {
  test(`reflow at 400% equivalent on ${path}`, async ({ page }) => {
    await page.goto(path)
    await expect(page).toHaveURL(new RegExp(path + "$"))
    await expect(page.locator("h1").first()).toBeVisible()
    await page.evaluate(() => document.fonts.ready.then(() => true))
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  })
}

test("guest login and composer reflow at 400% equivalent", async ({ page, context }) => {
  await context.clearCookies()
  await page.goto("/login")
  const guest = page.getByRole("button", { name: "Continue as guest" })
  await expect(guest).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
  await guest.click()
  const welcome = page.getByRole("dialog", { name: "Get the most out of AURA" })
  await expect(welcome).toBeVisible()
  expect(await welcome.evaluate(dialog => dialog.scrollWidth <= dialog.clientWidth)).toBe(true)
  await welcome.getByRole("button", { name: "Continue as guest" }).click()
  await page.getByLabel("Message AURA").fill("Test question")
  await expect(page.getByLabel("Send message")).toBeEnabled()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})
