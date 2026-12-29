import { expect } from "@playwright/test"

import { test } from "./signed-in"

test("Ctrl+K goes to a screen, and each chat has its own address", async ({ page }) => {
  const chat = (id: string, title: string, updatedAt: number) => ({
    id, title, updatedAt, messages: [{ role: "user", content: title, timestamp: updatedAt }, { role: "assistant", content: `About ${title}`, timestamp: updatedAt }],
  })
  await page.route("**/api/**", (route) => route.fulfill({ json: {} }))
  await page.route("**/api/auth/session", (route) => route.fulfill({
    json: { user: { role: "student", erpId: "202401001", email: "202401001@dau.ac.in", name: "Test" }, expires: "2099-01-01T00:00:00Z" },
  }))
  await page.route("**/api/auth/history", (route) => route.fulfill({
    json: { threads: [chat("one", "Hostel rules", 2_000), chat("two", "Library hours", 1_000)] },
  }))

  await page.goto("/?chat=two")
  await expect(page.getByText("About Library hours")).toBeVisible()
  await expect(page).toHaveURL("/?chat=two")

  await page.keyboard.press("Control+k")
  const box = page.getByRole("combobox", { name: "Search screens, chats and actions" })
  await expect(box).toBeFocused()
  await box.fill("hostel")
  await page.keyboard.press("Enter")
  await expect(page.getByText("About Hostel rules")).toBeVisible()
  await expect(page).toHaveURL("/?chat=one")
  await page.reload()
  await expect(page.getByText("About Hostel rules")).toBeVisible()

  await page.keyboard.press("Control+k")
  await box.fill("security")
  await page.keyboard.press("Enter")
  await expect(page).toHaveURL("/settings/security")
  await page.keyboard.press("Control+k")
  await page.keyboard.press("Escape")
  await expect(box).toBeHidden()

  await page.keyboard.press("Control+k")
  await box.fill("new chat")
  await page.keyboard.press("Enter")
  await expect(page.getByLabel("Message AURA")).toBeVisible()
  await expect(page).toHaveURL("/")
})
