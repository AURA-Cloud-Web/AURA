import { readFileSync } from "node:fs"
// @vitest-environment node
import { beforeEach, describe, expect, it, vi } from "vitest"
import { jsonRequest, jsonResponse, makeUserSession } from "./helpers/test-utils"

const state = vi.hoisted(() => ({
  session: null as unknown,
}))

vi.mock("next-auth", () => ({ getServerSession: vi.fn(async () => state.session) }))
vi.mock("@/lib/auth/options", () => ({ authOptions: {} }))
vi.mock("@/lib/auth/internal-jwt", () => {
  const signInternalJwt = vi.fn(() => "signed-jwt")
  return {
    signInternalJwt,
    signSessionInternalJwt: vi.fn((u: { erpId?: string | null; role?: string } | null | undefined) =>
      u?.erpId && u?.role ? signInternalJwt() : null,
    ),
  }
})

import { RECORDING_TYPES, recordingName } from "../lib/recording"
import { POST as speechPost } from "../app/api/speech/route"
import { POST as pushSubscribePost } from "../app/api/push/subscribe/route"
import { GET as getUserBindings } from "../app/api/admin/users/[erpId]/bindings/route"
import { DELETE as deleteBinding } from "../app/api/admin/bindings/[bindingId]/route"
import { GET as getQueryDetail } from "../app/api/admin/queries/[id]/route"
import { GET as adminQueriesGet } from "../app/api/admin/queries/route"
import { GET as timetableChangesGet } from "../app/api/timetable/changes/route"

it.each([...RECORDING_TYPES, "audio/webm;codecs=opus", "video/webm", "audio/x-wav", "audio/mpeg", ""])(
  "gives a recording of type %s a name the backend accepts", (type) => {
    const allowed = readFileSync("../server/api/schemas.py", "utf8").match(/ALLOWED_AUDIO = \{(.*)\}/)![1]
    expect(allowed).toContain(`"${recordingName(type).replace("recording", "")}"`)
  },
)

describe("API BFF security & error-unwrapping routes", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    state.session = makeUserSession("admin", { erpId: "ADM1", email: "a@dau.ac.in" })
    global.fetch = vi.fn(async () => jsonResponse({ ok: true, text: "hello" })) as typeof fetch
  })

  it.each([
    ["audio/webm;codecs=opus", "recording.webm", 200],
    ["audio/ogg;codecs=opus", "recording.ogg", 200],
    ["audio/mp4", "recording.mp4", 200],
    ["audio/mp4;codecs=mp4a.40.2", recordingName("audio/mp4;codecs=mp4a.40.2"), 200],
    ["audio/aac", "recording.aac", 400],
  ] as const)("handles /api/speech MIME %s (%s -> %i)", async (mime, name, expectedStatus) => {
    const form = new FormData()
    form.append("audio", new Blob(["audio-bytes"], { type: mime }), name)
    const res = await speechPost(new Request("http://localhost:3000/api/speech", { method: "POST", body: form }))
    expect(res.status).toBe(expectedStatus)
    expect(global.fetch).toHaveBeenCalledTimes(expectedStatus === 200 ? 1 : 0)
  })

  it.each([
    ["admin user bindings", () => getUserBindings(new Request("http://localhost/api/admin/users/..%2Fetc/bindings"), { params: Promise.resolve({ erpId: "../etc" }) })],
    ["admin binding delete", () => deleteBinding(new Request("http://localhost/api/admin/bindings/bad", { method: "DELETE" }), { params: Promise.resolve({ bindingId: "../secret" }) })],
    ["admin query detail", () => getQueryDetail(new Request("http://localhost/api/admin/queries/bad"), { params: Promise.resolve({ id: "../secret" }) })],
  ])("rejects path traversal on %s without calling backend", async (_label, invoke) => {
    const res = await invoke()
    expect(res.status).toBe(400)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it("permits dotted faculty ERP IDs on admin user bindings", async () => {
    const res = await getUserBindings(
      new Request("http://localhost/api/admin/users/FAC_ABHIJIT.M/bindings"),
      { params: Promise.resolve({ erpId: "FAC_ABHIJIT.M" }) },
    )
    expect(res.status).toBe(200)
    expect(String(vi.mocked(global.fetch).mock.calls[0][0])).toContain("/admin/users/FAC_ABHIJIT.M/bindings")
  })

  it("rejects SSRF push endpoints in /api/push/subscribe", async () => {
    const badRes = await pushSubscribePost(
      jsonRequest("http://localhost:3000/api/push/subscribe", {
        endpoint: "http://127.0.0.1:8000/internal",
        keys: { p256dh: "abc", auth: "def" },
      }),
    )
    expect(badRes.status).toBe(400)
    expect(global.fetch).not.toHaveBeenCalled()
  })

  it.each([
    [
      "admin queries",
      makeUserSession("admin", { erpId: "ADM123", email: "demo.admin@dau.ac.in" }),
      "Admin access required.",
      () => adminQueriesGet(new Request("http://localhost:3000/api/admin/queries")),
    ],
    [
      "timetable changes",
      makeUserSession("faculty", { erpId: "FAC123", email: "demo.faculty@dau.ac.in" }),
      "Only students have a personal timetable.",
      () => timetableChangesGet(),
    ],
  ])("unwraps backend JSON detail cleanly for %s", async (_label, sess, detail, invoke) => {
    state.session = sess
    global.fetch = vi.fn(async () => jsonResponse({ detail }, 403)) as typeof fetch
    const res = await invoke()
    expect(res.status).toBe(403)
    expect(await res.json()).toEqual({ error: detail })
  })
})
