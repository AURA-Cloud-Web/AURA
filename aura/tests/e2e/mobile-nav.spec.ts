import { expect } from "@playwright/test"
import { test } from "./signed-in"

const PLACES = ["Chat", "Dashboard", "Pulse", "Book", "Settings"]
const PAGES = [["/", "Chat"], ["/dashboard", "Dashboard"], ["/pulse", "Pulse"], ["/book", "Book"], ["/settings", "Settings"], ["/settings/security", "Settings"]]

test("a phone has the same bar at the bottom of every page", async ({ page }) => {
  const replies: Record<string, object> = {
    "/api/auth/session": {
      user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
      expires: "2099-01-01T00:00:00.000Z",
    },
    "/api/pulse": { min_reviews: 3, professor: [], course: [], food: [], issues: [] },
  }
  await page.route("**/api/**", (route) => route.fulfill({ json: replies[new URL(route.request().url()).pathname] ?? {} }))
  await page.setViewportSize({ width: 390, height: 780 })
  const bar = page.getByRole("navigation", { name: "Mobile navigation" })
  for (const [path, current] of PAGES) {
    await page.goto(path)
    await expect(bar.getByRole("link"), path).toHaveText(PLACES)
    await expect(bar.locator("[aria-current=page]"), path).toHaveText(current)
    const box = (await bar.boundingBox())!
    expect([box.x, box.y + box.height, box.width], path).toEqual([0, 780, 390])
  }

  // On the chat page the question box sits above the bar, and the menu holds only the chats.
  await page.goto("/")
  await expect(bar).toBeVisible()
  const question = (await page.getByRole("textbox").first().boundingBox())!
  expect(question.y + question.height).toBeLessThan((await bar.boundingBox())!.y)
  await page.getByLabel("Open menu").click()
  const chats = page.getByRole("dialog", { name: "Your chats" })
  await expect(chats.getByRole("button", { name: "New chat" })).toBeVisible()
  await expect(chats.getByRole("link")).toHaveCount(0)
  await page.keyboard.press("Escape")

  await bar.getByRole("link", { name: "Dashboard" }).click()
  await expect(page).toHaveURL(/\/dashboard$/)

  // A laptop keeps its side navigation instead.
  await page.setViewportSize({ width: 1280, height: 800 })
  await expect(bar).toBeHidden()
  await page.goto("/")
  await expect(page.getByLabel("Hide sidebar")).toBeVisible()
  await expect(bar).toBeHidden()
})
