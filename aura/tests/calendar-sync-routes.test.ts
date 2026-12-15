import { afterEach, expect, it, vi } from "vitest"

vi.mock("next-auth", () => ({
  getServerSession: vi.fn(async () => ({ user: { erpId: "S1", role: "student" } })),
}))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/auth/internal-jwt", () => ({
  signInternalJwt: () => "signed-student",
  signSessionInternalJwt: (u: { erpId?: string | null; role?: string } | null | undefined) =>
    u?.erpId && u?.role ? "signed-student" : null,
}))

import { GET, POST } from "../app/api/calendar/timetable/sync/route"

afterEach(() => vi.unstubAllGlobals())

it("preserves the accepted status and polls the student’s specific job", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ status: "queued", job_id: "job/1" }, { status: 202 }))
    .mockResolvedValueOnce(Response.json({
      status: "COMPLETED", created: 3, updated: 2, removed: 1, errors: ["internal Calendar API details"],
    }))
  vi.stubGlobal("fetch", fetch)

  const accepted = await POST()
  expect(accepted.status).toBe(202)
  expect(await accepted.json()).toEqual({ status: "queued", job_id: "job/1" })
  const status = await GET(new Request("https://aura.example/api/calendar/timetable/sync?job_id=job%2F1"))
  expect(status.status).toBe(200)
  expect(await status.json()).toEqual({ state: "completed", created: 3, updated: 2, removed: 1, hasWarnings: true })
  expect(fetch.mock.calls[1][0]).toMatch(/\/calendar\/timetable\/sync\/status\?job_id=job%2F1$/)
  expect(fetch.mock.calls[1][1].headers).toEqual({ Authorization: "Bearer signed-student" })
})
