import { expect, type Locator } from "@playwright/test"
import { test } from "./signed-in"

const slot = {
  date: "2027-01-05", start_time: "15:00", end_time: "15:30", duration_minutes: 30, location: "FB 2101",
  start_at: "2027-01-05T15:00:00+05:30", end_at: "2027-01-05T15:30:00+05:30",
}

test("a student books a professor by chat, from the sidebar", async ({ page }) => {
  let sent: Record<string, unknown> | undefined
  await page.route("**/api/**", (route) => {
    const { pathname } = new URL(route.request().url())
    if (pathname === "/api/auth/session") {
      return route.fulfill({ json: { user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" }, expires: "2099-01-01T00:00:00.000Z" } })
    }
    if (pathname === "/api/calendar/directory/search") {
      return route.fulfill({ json: { results: [{ erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", role: "faculty", department: "ICT" }] } })
    }
    if (pathname.startsWith("/api/calendar/availability/faculty/")) {
      return route.fulfill({ json: { completeness: "complete", warnings: [], slots: [slot] } })
    }
    if (pathname === "/api/calendar/bookings" && route.request().method() === "POST") {
      sent = route.request().postDataJSON()
      return route.fulfill({ status: 201, json: { ...slot, booking_id: "b1", status: "pending_confirmation", participants: [] } })
    }
    return route.fulfill({ json: {} })
  })

  await page.goto("/dashboard")
  await page.getByRole("link", { name: "Booking assistant" }).click()
  await page.getByRole("button", { name: "Meet a professor" }).click()

  // The next answer can be typed at once, without clicking the box.
  await expect(page.getByLabel("Your answer")).toBeFocused()
  await page.keyboard.type("Abhishek")
  await page.keyboard.press("Enter")
  await page.getByRole("button", { name: /Prof\. Abhishek Gupta/ }).click()
  await page.getByRole("button", { name: "30 min" }).click()
  await page.getByRole("button", { name: "Suggest a time" }).click()
  await page.getByRole("button", { name: /15:00 – 15:30/ }).click()
  await page.getByRole("button", { name: "Project discussion" }).click()
  await page.getByRole("button", { name: "Skip" }).click()
  await expect(page.getByText("Please check this before I send it")).toBeInViewport()

  await page.setViewportSize({ width: 390, height: 700 })
  expect(sent).toBeUndefined()
  await page.getByRole("button", { name: "Yes, send request" }).click()
  await expect(page.getByText(/Request sent to Prof\. Abhishek Gupta/)).toBeInViewport()
  // On a phone the text box must not cover the last option, and the header stays in place.
  expect(await page.locator("header").first().evaluate((el) => el.getBoundingClientRect().top)).toBeGreaterThanOrEqual(0)
  const bottomOf = async (locator: Locator) => locator.evaluate((el) => el.getBoundingClientRect().bottom)
  const boxTop = () => page.getByLabel("Your answer").evaluate((el) => el.closest("form")!.getBoundingClientRect().top)
  await expect.poll(async () => (await boxTop()) - (await bottomOf(page.getByRole("button", { name: "Something else" })))).toBeGreaterThanOrEqual(0)
  expect(sent).toMatchObject({ host_erp_id: "FAC_AG1", title: "Project discussion", start_at: slot.start_at })
})
