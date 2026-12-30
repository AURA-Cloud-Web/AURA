import { expect } from "@playwright/test"
import { test } from "./signed-in"

test.describe("Calendar Phase 3 Goals Dashboard & Preferences E2E", () => {
  test("manages goals lifecycle, pending approvals, preferences, and automation disable", async ({ page }) => {
    let automationDisabled = false
    let automationLevel = 1
    let goalStatus = "ACTIVE"
    let approved = false

    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", name: "Student One" },
          expires: "2099-01-01T00:00:00.000Z",
        }),
      })
    })
    await page.route("**/api/timetable/me", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ cohort: { year: 3, sem: 6, sec: "A" }, timetable: [] }) })
    })
    await page.route("**/api/calendar/status", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ available: true, linked: true, can_sync_timetable: true }) })
    })
    await page.route("**/api/calendar/goals", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ goal_id: "g-new" }) })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          goals: [
            {
              goal_id: "g-1",
              title: "ML Revision Target",
              target_minutes: 600,
              completed_minutes: 180,
              scheduled_minutes: 120,
              remaining_minutes: 420,
              priority: 5,
              automation_level: automationLevel,
              status: goalStatus,
              current_revision: 2,
            },
          ],
          pending_approvals: approved
            ? []
            : [
                {
                  goal_id: "g-1",
                  revision: 2,
                  trigger_type: "calendar_conflict",
                  status: "pending",
                  approval_status: "pending",
                  reason_summary: "Slot moved after lecture reschedule",
                  plan_snapshot: { objective: "Approve ML Replan", plan_items: [] },
                },
              ],
          recommendations: [],
          notifications: [],
          action_history: [],
          automation_policy: { automation_level: automationLevel, automation_disabled: automationDisabled },
        }),
      })
    })
    await page.route("**/api/calendar/goals/*/action", async (route) => {
      const payload = route.request().postDataJSON() as { action: string }
      if (payload.action === "pause") goalStatus = "PAUSED"
      if (payload.action === "resume") goalStatus = "ACTIVE"
      if (payload.action === "approve") approved = true
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) })
    })
    await page.route("**/api/calendar/scheduling-preferences", async (route) => {
      if (route.request().method() === "PUT") {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          preferred_days: ["Monday", "Wednesday", "Friday"],
          preferred_windows: [{ start_time: "18:00", end_time: "21:00" }],
          morning_evening_bias: "evening",
          min_break_minutes: 15,
          max_daily_study_minutes: 240,
          preferred_session_minutes: 60,
          max_sessions_per_day: 3,
          avoid_late_night: true,
          late_night_cutoff_hour: 22,
          lecture_buffer_minutes: 15,
          exam_priority_weight: 1.5,
          blocked_windows: [],
        }),
      })
    })
    await page.route("**/api/calendar/automation-policy**", async (route) => {
      if (route.request().url().endsWith("/disable")) {
        automationDisabled = true
        automationLevel = 0
      } else if (route.request().method() === "PUT") {
        const body = route.request().postDataJSON() as { automation_level: number }
        automationLevel = body.automation_level
        automationDisabled = false
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ automation_level: automationLevel, automation_disabled: automationDisabled, advanced_automation_allowed: false }),
      })
    })

    await page.goto("/dashboard?tab=goals")
    await expect(page.getByText("ML Revision Target")).toBeVisible()
    await expect(page.getByText("Approve ML Replan")).toBeVisible()

    await page.getByRole("button", { name: "Approve" }).click()
    await expect(page.getByText("Approve ML Replan")).not.toBeVisible()

    await page.getByRole("button", { name: "Pause", exact: true }).click()
    await expect(page.getByRole("article").getByText("PAUSED", { exact: true })).toBeVisible()

    await page.goto("/settings/calendar")
    await expect(page.getByRole("heading", { name: "Scheduling Preferences" })).toBeVisible()
    await page.getByRole("button", { name: "Save Scheduling Preferences" }).click()
    await page.locator("#disable-automation-btn").click()
    await expect(page.getByRole("button", { name: "Automation Disabled" })).toBeVisible()
  })
})
