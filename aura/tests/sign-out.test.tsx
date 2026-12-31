import { act, renderHook, waitFor } from "@testing-library/react"
import { signOut } from "next-auth/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { usePushNotifications } from "@/hooks/use-push-notifications"
import { signOutHere } from "@/lib/sign-out"
import { jsonResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ signOut: vi.fn(async () => ({ url: "/login" })) }))
vi.mock("@/lib/toast", () => ({ toastError: vi.fn() }))

const endpoint = "https://fcm.googleapis.com/fcm/send/one"
let subscription: { endpoint: string; toJSON: () => object; unsubscribe: ReturnType<typeof vi.fn> } | null
let pages: Set<string>

function subscribed() {
  return {
    endpoint, toJSON: () => ({ endpoint, keys: { p256dh: "p", auth: "a" } }),
    unsubscribe: vi.fn(async () => { subscription = null; return true }),
  }
}

beforeEach(() => {
  localStorage.clear()
  subscription = subscribed()
  pages = new Set(["pages", "pages-rsc", "chat-page", "serwist-precache-v2-https://aura/"])
  const registration = {
    pushManager: { getSubscription: async () => subscription, subscribe: async () => (subscription = subscribed()) },
  }
  vi.stubGlobal("PushManager", class {})
  vi.stubGlobal("Notification", { permission: "granted", requestPermission: async () => "granted" })
  vi.stubGlobal("caches", { keys: async () => [...pages], delete: async (name: string) => pages.delete(name) })
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true, value: { register: async () => registration, getRegistration: async () => registration },
  })
  vi.spyOn(console, "error").mockImplementation(() => undefined)
})
afterEach(() => {
  Reflect.deleteProperty(navigator, "serviceWorker")
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it("leaves nothing personal on the device after signing out", async () => {
  const personal = ["aura-threads-v3:account%3A1", "aura-profile-v3:account%3A1", "aura-active-thread-v3:account%3A1",
    "aura-draft-v1:question:account%3A1", "aura-threads-v3:guest%3A2"]
  for (const key of [...personal, "aura-theme", "aura-quota-guest"]) localStorage.setItem(key, "x")
  const theirs = subscription!
  global.fetch = vi.fn(async () => jsonResponse({ status: "unsubscribed" }))
  // A chat that is still open writes itself once more while the session ends.
  vi.mocked(signOut).mockImplementationOnce(async () => { localStorage.setItem(personal[0], "again"); return undefined as never })

  await signOutHere()

  expect(Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index)).sort()).toEqual(["aura-quota-guest", "aura-theme"])
  expect([...pages]).toEqual(["serwist-precache-v2-https://aura/"])
  expect(global.fetch).toHaveBeenCalledExactlyOnceWith(
    `/api/push/subscribe?endpoint=${encodeURIComponent(endpoint)}`, expect.objectContaining({ method: "DELETE" }))
  expect(theirs.unsubscribe).toHaveBeenCalled()
})

it("signs out and stops notifications here when the server can't be reached", async () => {
  global.fetch = vi.fn(async () => { throw new TypeError("offline") })
  await signOutHere()
  expect(signOut).toHaveBeenCalled()
  expect(subscription).toBeNull()
})

it.each([
  ["the person's own", () => jsonResponse({ subscribed: true }), "subscribed"],
  ["someone else's", () => jsonResponse({ subscribed: false }), "unsubscribed"],
  ["not known, because the server is starting", () => jsonResponse({}, 502), "subscribed"],
])("shows the switch right when this browser's notifications are %s", async (_whose, answer, status) => {
  global.fetch = vi.fn(async () => answer())
  const { result } = renderHook(() => usePushNotifications())
  await waitFor(() => expect(result.current.status).toBe(status))
  expect(subscription === null).toBe(status === "unsubscribed")
})

it("shows the switch off next time when turning it on failed", async () => {
  subscription = null
  global.fetch = vi.fn(async (url) =>
    String(url).endsWith("vapid-public-key") ? jsonResponse({ publicKey: "AAAA" }) : jsonResponse({}, 502))
  const first = renderHook(() => usePushNotifications())
  await waitFor(() => expect(first.result.current.status).toBe("unsubscribed"))
  await act(() => first.result.current.subscribe())
  first.unmount()
  const again = renderHook(() => usePushNotifications())
  await waitFor(() => expect(again.result.current.status).toBe("unsubscribed"))
})
