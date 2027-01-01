import { expect, test, type Page } from "@playwright/test"

const source = {
  file: "b_tech_scholarships_at_dau.md",
  title: "B.Tech. Scholarships at DAU",
  path: "admissions/scholarships/b_tech_scholarships_at_dau.md",
  startLine: 13,
  endLine: 13,
  visibility: "public",
}
const answer = [
  "DAU describes two scholarship categories for B.Tech. students [1].",
  "| Category | Eligibility | Reimbursement |",
  "| --- | --- | --- |",
  "| Merit | Program toppers from the second semester | Full tuition |",
  "| Merit cum Means | Based on income | 70% or 50% |",
].join("\n")

function stream(...events: object[]) {
  return {
    contentType: "text/event-stream",
    body: events.map(event => `data: ${JSON.stringify(event)}\n\n`).join("") + "data: [DONE]\n\n",
  }
}

async function guest(page: Page) {
  await page.goto("/login")
  await page.getByRole("button", { name: "Continue as guest" }).click()
  await page.getByRole("dialog").getByRole("button", { name: "Continue as guest" }).click()
  await expect(page.getByText("3 messages left")).toBeVisible()
  return page.getByLabel("Message AURA")
}

// These cases intercept chat and document requests. A service worker can
// otherwise take over the request before the Playwright fixture sees it.
test.use({ serviceWorkers: "block" })

test("matches sources to a completed turn and preserves the exact cited lines", async ({ page }) => {
  await page.route("**/api/chat", route => route.fulfill(stream(
    { type: "text-delta", delta: answer },
    { type: "citations", citations: [source] },
  )))
  await page.route("**/api/documents?*", route => route.fulfill({
    json: { path: source.path, content: ["---", "title: Test", "---", ...Array(9).fill(""), "Cited text", "Adjacent text"].join("\n") },
  }))
  const input = await guest(page)
  await input.fill("B.Tech.")
  await input.press("Shift+Enter")
  await expect(input).toHaveValue("B.Tech.\n")
  await input.press("Enter")
  const sources = page.getByRole("region", { name: "Sources" })
  const view = sources.getByRole("button", { name: /View source 1/ })
  await view.click()
  const drawer = page.getByRole("dialog")
  await expect(drawer.locator("blockquote")).toHaveText("Cited text")
  await expect(drawer.getByText("Line 13")).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(view).toBeFocused()
  await page.getByRole("button", { name: "New chat" }).click()
  await expect(sources).toHaveCount(0)
  await page.getByLabel("Filter conversations").fill("nothing matches")
  await expect(page.getByText("No matching conversations.")).toBeVisible()
  await page.getByLabel("Filter conversations").clear()
  const history = page.getByRole("navigation", { name: "Conversation history" })
  await history.getByRole("button", { name: "B.Tech.", exact: true }).click()
  await expect(view).toBeVisible()
  await history.getByRole("button", { name: /Delete/ }).click()
  await expect(view).toHaveCount(0)
  await page.getByRole("button", { name: "Undo" }).click()
  await expect(view).toBeVisible()
  await history.getByRole("button", { name: /Delete/ }).click()
  await expect(view).toHaveCount(0)
})

test("keeps evidence off a failed reply and offers a single retry", async ({ page }) => {
  let count = 0
  await page.route("**/api/chat", route => route.fulfill(++count === 1 ? stream(
    { type: "text-delta", delta: "Incomplete response [1]" },
    { type: "citations", citations: [source] },
    { type: "error", code: "REQUEST_DEADLINE" },
  ) : stream({ type: "text-delta", delta: "No matching document." })))
  const input = await guest(page)
  await input.fill("Test question")
  await input.press("Enter")
  await expect(page.getByText("Response incomplete")).toBeVisible()
  await expect(page.getByRole("button", { name: /View source/ })).toHaveCount(0)
  await page.getByRole("button", { name: "Try regenerating" }).click()
  await expect(page.getByText("No matching document.")).toBeVisible()
  await expect(page.getByText("No sources were provided for this reply.")).toBeVisible()
  expect(count).toBe(2)
})

test("keeps long content, code and wide tables inside the workspace", async ({ page }) => {
  const block = "\n\n```text\n" + "x".repeat(300) + "\n```"
  await page.route("**/api/chat", route => route.fulfill(stream(
    { type: "text-delta", delta: answer + block + "\n\n" + "Long text. ".repeat(400) },
    { type: "citations", citations: [source] },
  )))
  const input = await guest(page)
  await input.fill("a".repeat(500))
  await input.press("Enter")
  await expect(page.getByLabel("Copy code")).toBeVisible()
  await expect(page.locator("pre pre")).toHaveCount(0)
  for (const width of [1920, 1440, 1280, 1024, 768, 430, 390, 360]) {
    await page.setViewportSize({ width, height: width < 768 ? 780 : 900 })
    await expect(page.getByLabel(width < 1024 ? "Open menu" : "Hide sidebar")).toBeVisible()
    await expect(input).toBeInViewport()
    const overflows = await page.locator("main, [role=log], article, form").evaluateAll(nodes =>
      nodes.filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.tagName))
    expect(overflows, `overflow at ${width}px`).toEqual([])
  }
  await page.getByLabel("Open menu").click()
  await expect(page.getByRole("dialog", { name: "Your chats" })).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(page.getByLabel("Open menu")).toBeFocused()
  await page.getByLabel("Clear chat").click()
  await expect(page.getByText("Try asking")).toBeVisible()
  await page.getByRole("button", { name: "Undo" }).click()
  await expect(page.getByLabel("Copy code")).toBeVisible()
})

test("a linked prompt waits for consent then streams through Next and FastAPI", async ({ page }) => {
  test.skip(process.env.AURA_BROWSER_CHAT !== "1", "Requires the offline Python chat fixture")
  await guest(page)
  const requests: string[] = []
  page.on("request", request => {
    if (new URL(request.url()).pathname === "/api/chat") requests.push(request.method())
  })
  await page.goto("/?prompt=Campus%20information%3F")
  const input = page.getByLabel("Message AURA")
  await expect(input).toHaveValue("Campus information?")
  await expect(page).not.toHaveURL(/prompt=/)
  expect(requests).toEqual([])
  await input.fill("Campus facilities?")
  await input.press("Enter")
  await expect(page.getByText("Offline answer for Campus facilities?", { exact: true })).toBeVisible()
  await expect(page.getByText("2 messages left")).toBeVisible()
  expect(requests).toEqual(["POST"])
})
