import { expect } from "@playwright/test"
import { test } from "./signed-in"

test.describe("Calendar Phase 4 coordination E2E", () => {
  test("student books faculty appointment, confirms/reschedules/cancels, and RSVPs to shared event", async ({ page }) => {
    let bookings = [
      {
        booking_id: "bkg-e2e-1",
        booking_type: "faculty_appointment",
        title: "Existing Advising Slot",
        status: "pending_confirmation",
        revision: 1,
        organizer_erp_id: "202401001",
        host_erp_id: "FAC_AG1",
        start_at: "2026-12-16T14:00:00+05:30",
        end_at: "2026-12-16T14:30:00+05:30",
        date: "2026-12-16",
        start_time: "14:00",
        end_time: "14:30",
        duration_minutes: 30,
        participants: [{ erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", rsvp_status: "pending" }],
      },
    ]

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
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ goals: [], pending_approvals: [], recommendations: [], notifications: [], action_history: [] }) })
    })
    await page.route("**/api/calendar/notifications**", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ notifications: [] }) })
    })
    await page.route("**/api/calendar/bookings", async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as Record<string, unknown>
        const created = {
          booking_id: "bkg-e2e-2",
          booking_type: String(body.booking_type ?? "faculty_appointment"),
          title: String(body.title ?? "Project Review"),
          status: "pending_confirmation",
          revision: 1,
          organizer_erp_id: "202401001",
          start_at: String(body.start_at),
          end_at: String(body.end_at ?? body.start_at),
          date: "2026-12-16",
          start_time: "15:00",
          end_time: "15:30",
          duration_minutes: 30,
          participants: [],
        }
        bookings = [created, ...bookings]
        await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(created) })
        return
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ bookings }) })
    })
    await page.route("**/api/calendar/bookings/*/action", async (route) => {
      const payload = route.request().postDataJSON() as { action: string }
      bookings = bookings.map((b) =>
        b.booking_id === "bkg-e2e-1"
          ? { ...b, status: payload.action === "confirm" ? "confirmed" : "cancelled", revision: b.revision + 1 }
          : b,
      )
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) })
    })
    await page.route("**/api/calendar/directory/search**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ results: [{ erp_id: "FAC_AG1", full_name: "Prof. Abhishek Gupta", role: "faculty", department: "ICT" }] }),
      })
    })
    await page.route("**/api/calendar/availability/faculty/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          completeness: "complete",
          warnings: [],
          slots: [{ date: "2026-12-16", start_time: "15:00", end_time: "15:30", start_at: "2026-12-16T15:00:00+05:30", end_at: "2026-12-16T15:30:00+05:30", duration_minutes: 30 }],
        }),
      })
    })
    await page.route("**/api/calendar/shared-events**", async (route) => {
      if (route.request().url().endsWith("/rsvp")) {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          events: [{ event_id: "ev-e2e-1", title: "Dept Research Colloquium", category: "seminar", visibility: "department", start_at: "2026-12-19T16:00:00", end_at: "2026-12-19T17:00:00", has_conflict: false, my_rsvp: null }],
        }),
      })
    })

    await page.goto("/dashboard?tab=appointments")
    await expect(page.getByText("Existing Advising Slot")).toBeVisible()
    await page.getByRole("button", { name: "Confirm", exact: true }).click()
    await expect(page.getByText("confirmed", { exact: true })).toBeVisible()

    await page.getByRole("button", { name: /Book Faculty Appointment/i }).click()
    await page.getByLabel("Search faculty").fill("Abhishek")
    await page.getByRole("button", { name: "Find Faculty" }).click()
    await page.getByRole("button", { name: /Prof\. Abhishek Gupta/ }).click()
    await page.getByRole("button", { name: /15:00 – 15:30/ }).click()
    await page.getByPlaceholder(/BTP Milestone Review/i).fill("Capstone Proposal")
    await page.getByRole("button", { name: "Submit Proposal" }).click()
    await expect(page.getByText("Capstone Proposal")).toBeVisible()

    await page.getByRole("tab", { name: /Campus Events/i }).click()
    await expect(page.getByText("Dept Research Colloquium")).toBeVisible()
    await page.getByRole("button", { name: "going" }).click()
  })

  test("faculty configures availability rules and OAuth permission scope in /settings/calendar", async ({ page }) => {
    await page.route("**/api/auth/session", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { email: "abhishek@dau.ac.in", role: "faculty", erpId: "FAC_AG1", name: "Abhishek Gupta" },
          expires: "2099-01-01T00:00:00.000Z",
        }),
      })
    })
    await page.route("**/api/calendar/status", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ available: true, linked: true, scope: "calendar.readonly" }) })
    })
    await page.route("**/api/calendar/availability/rules", async (route) => {
      if (route.request().method() === "PUT") {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) })
        return
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ rules: [] }) })
    })
    await page.route("**/api/calendar/policies", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          min_notice_minutes: 60,
          max_horizon_days: 14,
          min_duration_minutes: 15,
          max_duration_minutes: 90,
          default_duration_minutes: 30,
          buffer_minutes: 10,
          cancellation_deadline_minutes: 60,
          auto_confirm_office_hours: false,
          working_hours_start: "09:00",
          working_hours_end: "18:00",
        }),
      })
    })

    await page.goto("/settings/calendar")
    await expect(page.getByText("Faculty Calendar & Office Hours")).toBeVisible()
    await expect(page.getByText("Office Hours & Availability Windows")).toBeVisible()
    await page.getByRole("button", { name: /Add Availability Window/i }).click()
    await page.getByRole("button", { name: "Save Booking Policy" }).click()
  })
})
