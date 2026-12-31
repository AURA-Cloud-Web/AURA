// @vitest-environment node
import { createHash } from "node:crypto"
import { NextRequest, type NextResponse } from "next/server"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { jsonResponse, makeUserSession } from "./helpers/test-utils"

const state = vi.hoisted(() => ({ session: null as unknown }))
vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => state.session) }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/api/backend", () => ({ backendUrl: (p: string) => `http://backend${p}` }))
vi.mock("@/lib/auth/internal-jwt", () => ({ signSessionInternalJwt: () => "token" }))

import { GET as callback } from "@/app/api/calendar/callback/route"
import { GET as connect } from "@/app/api/calendar/connect/route"

const COOKIE = "aura-calendar-link"
const request = (path: string, cookie?: string) =>
  new NextRequest(`https://aura.example${path}`, { headers: cookie ? { cookie: `${COOKIE}=${cookie}` } : {} })
const lastCall = () => vi.mocked(global.fetch).mock.calls.at(-1)

describe("linking a Google Calendar", () => {
  beforeEach(() => {
    state.session = makeUserSession("student", { erpId: "S1", email: "s1@dau.ac.in" })
    global.fetch = vi.fn(async () => jsonResponse({ url: "https://accounts.google.com/x", ok: true })) as typeof fetch
  })

  it("keeps the secret in a cookie and sends only its hash", async () => {
    const response = (await connect(request("/api/calendar/connect?return_to=/settings/calendar"))) as NextResponse
    const cookie = response.cookies.get(COOKIE)
    const [verifier, returnTo] = cookie!.value.split(":")
    expect(cookie).toMatchObject({ httpOnly: true, sameSite: "lax", path: "/api/calendar", maxAge: 600, secure: true })
    expect(returnTo).toBe("/settings/calendar")
    const url = new URL(String(lastCall()?.[0]))
    expect(url.searchParams.get("code_challenge")).toBe(createHash("sha256").update(verifier).digest("base64url"))
    expect(url.href).not.toContain(verifier)
    expect(JSON.stringify(await response.json())).not.toContain(verifier)
  })

  it("sets no cookie when the backend refuses to start", async () => {
    global.fetch = vi.fn(async () => jsonResponse({ detail: "no" }, 403)) as typeof fetch
    const response = await connect(request("/api/calendar/connect"))
    expect(response.status).toBe(403)
    expect(response.headers.get("set-cookie")).toBeNull()
  })

  it("finishes in the browser that started, then forgets the secret", async () => {
    const response = await callback(request("/api/calendar/callback?code=c&state=s", "secret:/"))
    expect(lastCall()?.[0]).toBe("http://backend/calendar/link")
    expect(JSON.parse(String(lastCall()?.[1]?.body))).toEqual({ code: "c", state: "s", code_verifier: "secret" })
    expect(response.headers.get("location")).toBe("https://aura.example/?calendar=connected")
    expect(response.cookies.get(COOKIE)).toMatchObject({ value: "", maxAge: 0 })
  })

  it.each([
    ["another browser", "/api/calendar/callback?code=c&state=s", undefined, "/dashboard"],
    ["a refusal at Google", "/api/calendar/callback?error=refused&state=s", "secret:/", "/"],
    ["a page that is not ours", "/api/calendar/callback?state=s", "secret://evil.example", "/dashboard"],
  ])("sends nothing to the backend for %s", async (_name, path, cookie, page) => {
    const response = await callback(request(path, cookie))
    expect(global.fetch).not.toHaveBeenCalled()
    expect(response.headers.get("location")).toBe(`https://aura.example${page}?calendar=failed`)
  })

  it("says that it failed when the backend refuses the link", async () => {
    global.fetch = vi.fn(async () => jsonResponse({ detail: "started in another account" }, 400)) as typeof fetch
    const response = await callback(request("/api/calendar/callback?code=c&state=s", "secret:/dashboard"))
    expect(response.headers.get("location")).toBe("https://aura.example/dashboard?calendar=failed")
  })
})
