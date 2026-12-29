import { expect } from "@playwright/test"
import { test } from "./signed-in"

const slot = {
  id: "s1", day_of_week: 0, day: "Monday", start_time: "09:00", end_time: "10:00", course_code: "CT303",
  course_name: "Data Communication", session_type: "lecture", is_custom: false,
}
const answers: Record<string, unknown> = {
  "/api/auth/session": {
    user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
    expires: "2099-01-01T00:00:00.000Z",
  },
  "/api/timetable/me": {
    cohort: { year: 3, sem: 5, sec: "A" }, timetable: [slot],
    electives_configured: true, lab_group_configured: true, needs_configuration: false,
  },
}

/** WCAG contrast of two "rgb(r, g, b)" colours. */
function contrast(one: string, two: string): number {
  const [light, dark] = [one, two].map((color) => {
    const [r, g, b] = color.match(/[\d.]+/g)!.map(Number).map((v) => v / 255)
      .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }).sort((a, b) => b - a)
  return (light + 0.05) / (dark + 0.05)
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`the class window works from the keyboard and shows its fields in ${colorScheme}`, async ({ page }) => {
    await page.route("**/api/**", (route) =>
      route.fulfill({ json: answers[new URL(route.request().url()).pathname] ?? {} }))
    await page.emulateMedia({ colorScheme })
    await page.goto("/dashboard")
    await page.getByRole("button", { name: "Edit", exact: true }).click()

    const opener = page.getByRole("button", { name: /CT303/ }).filter({ visible: true }).first()
    await opener.focus()
    await page.keyboard.press("Enter")
    const dialog = page.getByRole("dialog", { name: "Edit class" })
    await expect(dialog).toBeVisible()

    // Tab stays inside the window. The browser's own bar takes a turn, as the page body.
    for (let i = 0; i < 15; i += 1) {
      await page.keyboard.press("Tab")
      expect(await page.evaluate(() =>
        document.activeElement === document.body || Boolean(document.activeElement?.closest("dialog")))).toBe(true)
    }

    const room = dialog.getByLabel("Room")
    await dialog.getByLabel("Faculty").focus()
    const colors = await room.evaluate((el) => {
      const style = getComputedStyle(el)
      return { line: style.borderTopColor, inside: style.backgroundColor, around: getComputedStyle(el.closest("dialog")!).backgroundColor }
    })
    expect(contrast(colors.line, colors.inside)).toBeGreaterThanOrEqual(3)
    expect(contrast(colors.line, colors.around)).toBeGreaterThanOrEqual(3)

    // A field that needs fixing keeps its red edge.
    await room.evaluate((el) => el.setAttribute("aria-invalid", "true"))
    await expect(room).not.toHaveCSS("border-top-color", colors.line)

    await page.keyboard.press("Escape")
    await expect(dialog).toBeHidden()
    await expect(opener).toBeFocused()
  })
}
