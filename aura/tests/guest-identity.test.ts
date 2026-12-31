import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { GUEST_ID_COOKIE, GUEST_SECRET_COOKIE, guestErpId, guestSource, readOrMintGuestCookies } from "@/lib/auth/guest-identity"

const jar = (id?: string, secret?: string) => ({
  get: (name: string) => {
    const value = name === GUEST_ID_COOKIE ? id : name === GUEST_SECRET_COOKIE ? secret : undefined
    return value === undefined ? undefined : { value }
  },
})
const from = (address?: string) => guestSource(new Headers(address ? { "x-real-ip": address } : {}))

beforeEach(() => vi.stubEnv("INTERNAL_JWT_SECRET", "test-only-guest-secret"))
afterEach(() => vi.unstubAllEnvs())

describe("guest cookies", () => {
  it("keeps the pair this server issued, with the same allowance", () => {
    const first = readOrMintGuestCookies(jar())
    expect(first.isNew).toBe(true)
    const again = readOrMintGuestCookies(jar(first.guestId, first.guestSecret))
    expect(again).toEqual({ ...first, isNew: false })
    expect(guestErpId(again)).toBe(guestErpId(first))
  })

  it("replaces a pair this server did not issue", () => {
    const real = readOrMintGuestCookies(jar())
    for (const [id, secret] of [
      ["GUEST-made-up", "made-up"],
      ["GUEST-made-up", real.guestSecret],
      [real.guestId, "é".repeat(32)],
      [real.guestId, undefined],
      [undefined, real.guestSecret],
      ["", ""],
    ]) {
      const issued = readOrMintGuestCookies(jar(id, secret))
      expect(issued.isNew).toBe(true)
      expect(issued.guestId).not.toBe(id)
      expect(readOrMintGuestCookies(jar(issued.guestId, issued.guestSecret)).isNew).toBe(false)
    }
  })
})

describe("the network a guest writes from", () => {
  it("is only read on Vercel, which sets the header itself", () => {
    vi.stubEnv("VERCEL", "")
    expect(from("192.0.2.1")).toBeUndefined()
    vi.stubEnv("VERCEL", "1")
    expect(from()).toBeUndefined()
    expect(from("192.0.2.1")).toMatch(/^[0-9a-f]{32}$/)
  })

  it("is one value for an IPv4 address or an IPv6 /64", () => {
    vi.stubEnv("VERCEL", "1")
    expect(from("192.0.2.1")).toBe(from("192.0.2.1"))
    expect(from("192.0.2.1")).not.toBe(from("192.0.2.2"))
    expect(from("2001:db8:0:7::1")).toBe(from("2001:0DB8:0000:0007:aaaa:bbbb:cccc:dddd"))
    expect(from("2001:db8:0:7::1")).not.toBe(from("2001:db8:0:8::1"))
    expect(from("::1")).toBe(from("::2"))
  })
})
