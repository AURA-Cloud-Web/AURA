import { expect } from "@playwright/test"
import { test } from "./signed-in"

test("turning on two-factor login shows the recovery codes", async ({ page }) => {
  let enabled = false
  await page.route("**/api/**", (route) => {
    const { pathname } = new URL(route.request().url())
    if (pathname.endsWith("/two-factor/enable")) enabled = true
    const replies: Record<string, object> = {
      "/api/auth/csrf": { csrfToken: "token" },
      "/api/auth/session": {
        user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
        expires: "2099-01-01T00:00:00.000Z",
      },
      "/api/settings/devices": { devices: [], named: true },
      "/api/settings/two-factor": { available: true, enabled, recovery_codes_left: enabled ? 8 : 0, just_signed_in: true },
      "/api/settings/two-factor/setup": { secret: "ABCDEFGH", uri: "otpauth://totp/AURA?secret=ABCDEFGH" },
      "/api/settings/two-factor/enable": { recovery_codes: ["first-code", "second-code"], ticket: "ticket" },
    }
    return route.fulfill({ json: replies[pathname] ?? {} })
  })
  await page.goto("/settings/security")
  await page.getByRole("button", { name: "Set up two-factor login" }).click()
  await page.getByRole("textbox").fill("123456")
  await page.getByRole("button", { name: "Turn on" }).click()

  // They are shown once, so re-reading the session must not close the page under them.
  await expect(page.getByText("Two-factor login is on")).toBeVisible()
  await expect(page.getByText("first-code")).toBeVisible()
  await expect(page.getByText("second-code")).toBeVisible()
})
