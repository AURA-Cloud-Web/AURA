import { expect } from "@playwright/test"
import { test } from "./signed-in"

test("Back returns to the place on the page, and a link starts at the top", async ({ page }) => {
  const replies: Record<string, object> = {
    "/api/auth/session": {
      user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
      expires: "2099-01-01T00:00:00.000Z",
    },
    // Without keys, Settings counts this as a failed load and adds a notice that moves the page down.
    "/api/settings/llm-keys": { keys: { groq: { set: false }, gemini: { set: false } } },
  }
  await page.route("**/api/**", (route) => route.fulfill({
    json: replies[new URL(route.request().url()).pathname] ?? {},
  }))
  await page.setViewportSize({ width: 390, height: 500 })
  await page.goto("/settings")
  const main = page.locator("#main-content")
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible()
  await expect.poll(() => main.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(250)
  await main.evaluate((el) => { el.scrollTop = 200 })
  const link = page.locator('#main-content a[href="/settings/api-keys"]').first()
  await link.evaluate((el: HTMLElement) => el.click())
  await expect(page).toHaveURL(/api-keys$/)
  await expect.poll(() => main.evaluate((el) => el.scrollTop)).toBe(0)

  await page.goBack()
  await expect(page).toHaveURL(/settings$/)
  await expect.poll(() => main.evaluate((el) => Math.round(el.scrollTop))).toBe(200)
})
