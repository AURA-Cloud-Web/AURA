import { expect } from "@playwright/test"
import { test } from "./signed-in"

test.describe("Calendar Phase 2 agentic plan chat flows", () => {
  test("streams planning phases, supports Modify -> Confirm -> Completed, and backend Cancel", async ({ page }) => {
    const requests: Array<{ question: string; calendarAction?: Record<string, unknown> }> = []

    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { email: "202401001@dau.ac.in", role: "student", erpId: "202401001", fullName: "Student One" },
          expires: "2099-01-01T00:00:00.000Z",
        }),
      })
    })
    await page.route("**/api/settings/llm-keys", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ quota: { remaining: 10, ownKey: false } }) })
    })
    await page.route("**/api/auth/history", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ threads: [], ok: true }) })
    })
    await page.route("**/api/calendar/status", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ linked: true, can_sync_timetable: true }) })
    })

    await page.route("**/api/chat", async (route) => {
      const body = route.request().postDataJSON() as { question: string; calendarAction?: Record<string, unknown> }
      requests.push(body)
      const decision = body.calendarAction?.decision

      let sseBody = ""
      if (!decision) {
        sseBody = [
          { type: "calendar-status", phase: "planning", label: "Planning…" },
          { type: "calendar-status", phase: "checking_conflicts", label: "Checking conflicts…" },
          { type: "text-delta", delta: "Here is your ML revision plan." },
          {
            type: "calendar-action",
            action: {
              type: "calendar_plan",
              task_id: "task-e2e-1",
              plan_revision: 1,
              phase: "waiting_for_confirmation",
              objective: "Schedule ML revision before Monday",
              affected_count: 1,
              plan_items: [{
                action_id: "s1",
                action_type: "create_event",
                title: "ML Revision Session 1",
                date: "2026-12-13",
                start_time: "14:00",
                end_time: "16:00",
                duration_minutes: 120,
                calendar_id: "primary",
                conflict_status: "clear",
                reason: "Open 2h slot",
              }],
              alternatives: [{ slot_index: 0, date: "2026-12-14", start_time: "10:00", end_time: "12:00", duration_minutes: 120 }],
            },
          },
        ].map((e) => `data: ${JSON.stringify(e)}\n\n`).join("") + "data: [DONE]\n\n"
      } else if (decision === "modify") {
        sseBody = [
          { type: "text-delta", delta: "Updated to Friday evening." },
          {
            type: "calendar-action",
            action: {
              type: "calendar_plan",
              task_id: "task-e2e-1",
              plan_revision: 2,
              phase: "plan_ready",
              objective: "Schedule ML revision before Monday",
              affected_count: 1,
              plan_items: [{
                action_id: "s1",
                action_type: "create_event",
                title: "ML Revision Session 1 (Friday)",
                date: "2026-12-18",
                start_time: "18:00",
                end_time: "20:00",
                duration_minutes: 120,
                calendar_id: "primary",
                conflict_status: "clear",
              }],
            },
          },
        ].map((e) => `data: ${JSON.stringify(e)}\n\n`).join("") + "data: [DONE]\n\n"
      } else if (decision === "confirm") {
        sseBody = [
          { type: "calendar-status", phase: "executing" },
          { type: "calendar-status", phase: "verifying" },
          { type: "text-delta", delta: "Created and verified 1 event." },
          {
            type: "calendar-action",
            action: {
              type: "calendar_plan",
              task_id: "task-e2e-1",
              plan_revision: 2,
              phase: "completed",
              affected_count: 1,
              plan_items: [{
                action_id: "s1",
                action_type: "create_event",
                title: "ML Revision Session 1 (Friday)",
                date: "2026-12-18",
                start_time: "18:00",
                end_time: "20:00",
                duration_minutes: 120,
                calendar_id: "primary",
                conflict_status: "clear",
                status: "completed",
                verified: true,
              }],
              verification_summary: { verified_count: 1, total_count: 1, notes: ["Verified via Google Calendar"], complete: true },
            },
          },
        ].map((e) => `data: ${JSON.stringify(e)}\n\n`).join("") + "data: [DONE]\n\n"
      } else {
        sseBody = [
          { type: "text-delta", delta: "Plan cancelled." },
          { type: "calendar-action", action: { type: "calendar_plan", task_id: "task-e2e-1", plan_revision: 2, phase: "cancelled" } },
        ].map((e) => `data: ${JSON.stringify(e)}\n\n`).join("") + "data: [DONE]\n\n"
      }

      await route.fulfill({ status: 200, headers: { "Content-Type": "text/event-stream" }, body: sseBody })
    })

    await page.goto("/")
    const input = page.getByLabel("Message AURA")
    await input.fill("Schedule an ML revision session")
    await input.press("Enter")

    await expect(page.getByText("Waiting for your OK")).toBeVisible()
    await expect(page.getByText("ML Revision Session 1")).toBeVisible()

    await page.getByRole("button", { name: "Change" }).click()
    await page.getByLabel("Describe plan changes").fill("Move to Friday evening")
    await page.getByRole("button", { name: "Apply changes" }).click()

    await expect(page.getByText("ML Revision Session 1 (Friday)")).toBeVisible()
    expect(requests[1]?.calendarAction).toEqual({
      taskId: "task-e2e-1",
      planRevision: 1,
      decision: "modify",
      note: "Move to Friday evening",
    })

    await page.getByRole("button", { name: "Confirm", exact: true }).click()
    await expect(page.getByText("Done", { exact: true })).toBeVisible()
    await expect(page.getByText("1 of 1 changes checked in your calendar")).toBeVisible()
    expect(requests[2]?.calendarAction).toEqual({ taskId: "task-e2e-1", planRevision: 2, decision: "confirm" })

    // Second plan: verify backend Cancel transitions card to Cancelled
    await input.fill("Schedule another session")
    await input.press("Enter")
    await expect(page.getByRole("button", { name: "Cancel", exact: true })).toBeVisible()
    await page.getByRole("button", { name: "Cancel", exact: true }).click()
    await expect(page.getByText("Cancelled", { exact: true })).toBeVisible()
    expect(requests[4]?.calendarAction).toEqual({ taskId: "task-e2e-1", planRevision: 1, decision: "cancel" })
  })
})
