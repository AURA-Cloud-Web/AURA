import { expect } from "@playwright/test"
import { test } from "./signed-in"

const teacher = { id: "professor:one", category: "professor", code: null, title: "First Teacher", dish: null, n: 5, rating: 4.2 }
const DRAFT = "0f0e0d0c-0b0a-4a0b-8c0d-0e0f0a0b0c0d"

test("a student reads reviews and adds one from a phone", async ({ page }) => {
  let posted = false
  await page.setViewportSize({ width: 390, height: 800 })
  await page.route("**/api/**", (route) => {
    const { pathname } = new URL(route.request().url())
    if (pathname === "/api/auth/session") {
      return route.fulfill({ json: { user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" }, expires: "2099-01-01T00:00:00.000Z" } })
    }
    if (pathname === "/api/pulse") return route.fulfill({ json: { min_reviews: 3, professor: [teacher], course: [], food: [], issues: [] } })
    if (pathname === "/api/pulse/subject") {
      return route.fulfill({ json: { ...teacher, details: {}, reviews: [{ id: 1, rating: 4, body: "Clear explanations.", dish: null, month: "2026-11" }] } })
    }
    if (pathname === "/api/pulse/drafts") {
      return route.fulfill({ json: { id: DRAFT, body: "Explains with good examples.", rating: 5, dish: null, location: null } })
    }
    if (pathname === `/api/pulse/drafts/${DRAFT}/publish`) {
      posted = true
      return route.fulfill({ json: { message: "Published anonymously." } })
    }
    return route.fulfill({ json: {} })
  })

  await page.goto("/dashboard")
  await page.getByRole("link", { name: "Pulse" }).click()
  await page.getByRole("button", { name: /First Teacher/ }).click()
  await expect(page.getByText("Clear explanations.")).toBeVisible()
  await page.getByRole("dialog").getByRole("link", { name: "Write a review" }).click()

  await page.getByRole("button", { name: "5, excellent" }).click()
  await page.getByLabel("Your answer").fill("Explains with good examples")
  await page.getByRole("button", { name: "Send" }).click()
  await expect(page.getByText("Your name is not on it.")).toBeVisible()
  expect(posted).toBe(false)
  await page.getByRole("button", { name: "Post it" }).click()
  await expect(page.getByText("Posted without your name.")).toBeInViewport()
  expect(posted).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})
