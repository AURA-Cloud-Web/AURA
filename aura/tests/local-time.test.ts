import { afterEach, describe, expect, it, vi } from "vitest"
import { localTimeToInstant } from "@/lib/local-time"

describe("the end time of a role", () => {
  afterEach(() => vi.unstubAllEnvs())

  it("is sent as the moment that the admin picked", () => {
    vi.stubEnv("TZ", "Asia/Kolkata")
    expect(localTimeToInstant("2027-01-15T18:00")).toBe("2027-01-15T12:30:00.000Z")
    expect(localTimeToInstant("")).toBeNull()
  })
})
