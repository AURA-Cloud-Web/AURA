import { expect } from "@playwright/test"
import { test } from "./signed-in"

test.describe("Calendar settings mocked UI flows", () => {
  test("displays unavailable message gracefully when backend disables calendar sync", async ({ page }) => {
    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001" },
          expires: "2099-01-01T00:00:00.000Z",
        }),
      })
    })
    await page.route("**/api/calendar/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ available: false, linked: false, can_sync_timetable: false }),
      })
    })

    await page.goto("/settings/calendar")
    await expect(page.getByText("Google Calendar is not available on this server yet.")).toBeVisible()
  })

  test("handles connect -> sync queued -> failed -> disconnect error recovery", async ({ page }) => {
    let pollCount = 0
    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001" },
          expires: "2099-01-01T00:00:00.000Z",
        }),
      })
    })
    await page.route("**/api/calendar/status", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ available: true, linked: true, can_sync_timetable: true }),
      })
    })
    await page.route("**/api/calendar/timetable/sync**", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({
          status: 202,
          contentType: "application/json",
          body: JSON.stringify({ status: "queued", job_id: "e2e-job-1" }),
        })
        return
      }
      pollCount += 1
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(
          pollCount === 1
            ? { state: "syncing", phase: "queued", created: 0, updated: 0, removed: 0, hasWarnings: false }
            : { state: "failed", created: 0, updated: 0, removed: 0, hasWarnings: true },
        ),
      })
    })
    await page.route("**/api/calendar/disconnect", async (route) => {
      await route.fulfill({
        status: 502,
        contentType: "application/json",
        body: JSON.stringify({ error: "Could not disconnect Google Calendar." }),
      })
    })

    await page.goto("/settings/calendar")
    await expect(page.getByText("Connected", { exact: true })).toBeVisible()
    await page.locator("#google-calendar-sync-btn").click()
    await expect(page.getByText("Last sync failed")).toBeVisible()

    await page.locator("#google-calendar-disconnect-btn").click()
    await expect(page.locator("#google-calendar-disconnect-btn")).toBeVisible()
    await expect(page.getByText(/Could not disconnect Google Calendar/i)).toBeVisible()
  })
})
