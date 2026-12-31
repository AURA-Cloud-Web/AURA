import { expect, it } from "vitest"
import { backendDetail } from "@/lib/api/backend-detail"

it("extracts actionable messages without exposing validation records or server errors", async () => {
  const detail = (value: unknown, status = 422) =>
    backendDetail(Response.json({ detail: value }, { status }), "Try again")
  expect(await detail([{ input: "secret" }])).toBe("Try again")
  expect(await detail("internal", 500)).toBe("Try again")
  expect(await detail("Enable two-factor login", 403)).toBe("Enable two-factor login")
})
