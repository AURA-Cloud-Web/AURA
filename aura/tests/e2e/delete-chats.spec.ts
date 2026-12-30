import { expect } from "@playwright/test"
import { test } from "./signed-in"

for (const width of [390, 1280]) {
  test(`all chats can be deleted at ${width}px, after a question`, async ({ page }) => {
    const chat = (id: string) => ({ id, title: `Chat ${id}`, updatedAt: 1, messages: [{ role: "user", content: `About ${id}` }] })
    let threads = [chat("one"), chat("two")]
    let memoryCleared = false
    await page.route("**/api/**", (route) => {
      const request = route.request()
      const { pathname, search } = new URL(request.url())
      if (pathname === "/api/auth/session") {
        return route.fulfill({ json: {
          user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
          expires: "2099-01-01T00:00:00.000Z",
        } })
      }
      if (pathname === "/api/memory" && search === "?all=1") memoryCleared = true
      if (pathname === "/api/auth/history") {
        if (request.method() === "PATCH" && request.postDataJSON().clearedAt) threads = []
        return route.fulfill({ json: { threads, deletedIds: [], clearedAt: 0 } })
      }
      return route.fulfill({ json: {} })
    })
    await page.setViewportSize({ width, height: 780 })
    await page.goto("/")
    await expect(page.getByText("About one")).toBeVisible()

    const start = async () => {
      if (width < 1024) await page.getByLabel("Open menu").click()
      await page.getByRole("button", { name: "Delete all chats" }).click()
    }
    const question = page.getByRole("dialog", { name: "Delete all chats" })
    await start()
    await question.getByRole("button", { name: "Cancel" }).click()
    await expect(question).toBeHidden()
    expect(threads).toHaveLength(2)

    await start()
    await question.getByRole("button", { name: "Delete all" }).click()
    await expect(page.getByText("All chats deleted")).toBeVisible()
    await expect(page.getByText("About one")).toBeHidden()
    expect(threads).toEqual([])
    expect(memoryCleared).toBe(true)
    await page.reload()
    await expect(page.getByRole("textbox")).toBeVisible()
    await expect(page.getByText(/^Chat (one|two)$/)).toHaveCount(0)
  })
}
