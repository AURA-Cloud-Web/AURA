import { act, renderHook, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"
import { useAuraChat } from "../hooks/use-aura-chat"
import { chatStorageKeys } from "../lib/auth/chat-storage"
import { clearDocumentCache, getCachedDocument, prefetchDocumentContent, setCachedDocument } from "../lib/document-cache"
import { jsonResponse, mockSessionValue, sseResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

function session(erpId: string, guest = false) {
  mockSessionValue(useSession, guest ? "guest" : "student", {
    erpId,
    ...(guest ? {} : { email: `${erpId}@dau.ac.in` }),
  })
}

const thread = (content: string) => ({ id: content, title: content, updatedAt: 1, messages: [{ role: "user", content }] })

describe("Account storage & document cache isolation", () => {
  beforeEach(() => {
    localStorage.clear()
    vi.clearAllMocks()
    global.fetch = vi.fn(async () => jsonResponse({ threads: [] }))
  })

  afterEach(() => {
    clearDocumentCache()
    vi.unstubAllGlobals()
  })

  it("isolates stored messages, profiles and saves when switching accounts", async () => {
    const a = chatStorageKeys("account:A")
    const b = chatStorageKeys("account:B")
    localStorage.setItem(a.threads, JSON.stringify([thread("A private text")]))
    localStorage.setItem(a.profile, JSON.stringify({ name: "Alice", program: "", year: "", interests: "" }))
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.messages[0]?.content).toBe("A private text"))
    session("B")
    rerender()
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    expect(result.current.messages).toEqual([])
    expect(result.current.threads).toEqual([])
    expect(result.current.studentProfile.name).toBe("")
    expect(localStorage.getItem(b.threads)).not.toContain("A private text")
    expect(localStorage.getItem(a.threads)).toContain("A private text")
    await act(async () => result.current.saveProfile({ name: "Bob", program: "", year: "", interests: "" }))
    expect(localStorage.getItem(b.profile)).toContain("Bob")
    expect(localStorage.getItem(a.profile)).toContain("Alice")
  })

  it("does not show a signed-in users transcript to a newly created guest", async () => {
    localStorage.setItem(chatStorageKeys("account:A").threads, JSON.stringify([thread("A private text")]))
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.messages).toHaveLength(1))
    session("GUEST-new", true)
    rerender()
    expect(result.current.messages).toEqual([])
    expect(result.current.threads).toEqual([])
  })

  it("ignores unowned legacy records and waits for session resolution", async () => {
    localStorage.setItem("aura-threads-v2", JSON.stringify([thread("Unowned text")]))
    localStorage.setItem(chatStorageKeys("account:A").threads, JSON.stringify([thread("A private text")]))
    vi.mocked(useSession).mockReturnValue({ data: null, status: "loading", update: vi.fn() })
    const { result, rerender } = renderHook(() => useAuraChat())
    expect(result.current.hasHydrated).toBe(false)
    expect(result.current.messages).toEqual([])
    session("A")
    rerender()
    await waitFor(() => expect(result.current.messages[0]?.content).toBe("A private text"))
    expect(result.current.threads.map((t) => t.title)).not.toContain("Unowned text")
  })

  it("discards history responses from a previous identity", async () => {
    let complete: ((value: Response) => void) | undefined
    global.fetch = vi.fn((input) =>
      String(input) === "/api/auth/history"
        ? new Promise<Response>((resolve) => { complete = resolve })
        : Promise.resolve(jsonResponse({})),
    )
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(complete).toBeDefined())
    const completeA = complete!
    session("B")
    rerender()
    await act(async () => completeA(jsonResponse({ threads: [thread("A server text")] })))
    expect(result.current.messages).toEqual([])
    expect(result.current.threads).toEqual([])
  })

  it("never uploads the previous accounts threads under the new session", async () => {
    localStorage.setItem(chatStorageKeys("account:A").threads, JSON.stringify([thread("A private text")]))
    global.fetch = vi.fn(async (input) =>
      String(input) === "/api/chat"
        ? sseResponse([{ type: "text-delta", delta: "New answer" }])
        : jsonResponse({ threads: [] }),
    )
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.messages).toHaveLength(1))
    session("B")
    rerender()
    await act(async () => result.current.handleSendMessage("B question"))
    const saves = vi.mocked(fetch).mock.calls.filter(([url, init]) => String(url) === "/api/auth/history" && init?.method === "POST")
    const owner = (init: RequestInit) => new Headers(init.headers).get("X-AURA-Account")
    expect(saves.some(([, init]) => owner(init!) === "B@dau.ac.in")).toBe(true)
    for (const [, init] of saves) {
      expect(JSON.parse(init!.body as string).email).toBe(owner(init!))
      expect((init!.body as string).includes("A private text")).toBe(owner(init!) === "A@dau.ac.in")
    }
  })

  it("keeps a late profile save out of the newly signed-in account", async () => {
    let complete: ((response: Response) => void) | undefined
    global.fetch = vi.fn((input, init) => {
      if (String(input) === "/api/profile/personal" && init?.method === "PUT") {
        expect(new Headers(init.headers).get("X-AURA-Account")).toBe("A@dau.ac.in")
        return new Promise<Response>((resolve) => { complete = resolve })
      }
      return Promise.resolve(jsonResponse({ threads: [], profile: null }))
    })
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    let pending!: Promise<void>
    act(() => { pending = result.current.saveProfile({ name: "Alice", program: "", year: "", interests: "" }) })
    await waitFor(() => expect(complete).toBeDefined())
    session("B")
    rerender()
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    await act(async () => {
      complete!(jsonResponse({ profile: { name: "Alice" } }))
      await expect(pending).rejects.toThrow("Account changed")
    })
    expect(result.current.studentProfile.name).toBe("")
    expect(localStorage.getItem(chatStorageKeys("account:B").profile)).not.toContain("Alice")
  })

  it("does not clear the new account's chats or memory after a late delete-all reply", async () => {
    let complete: ((response: Response) => void) | undefined
    localStorage.setItem(chatStorageKeys("account:A").threads, JSON.stringify([thread("A private text")]))
    localStorage.setItem(chatStorageKeys("account:B").threads, JSON.stringify([thread("B private text")]))
    global.fetch = vi.fn((input, init) => {
      if (String(input) === "/api/auth/history" && init?.method === "PATCH") {
        expect(new Headers(init.headers).get("X-AURA-Account")).toBe("A@dau.ac.in")
        return new Promise<Response>((resolve) => { complete = resolve })
      }
      return Promise.resolve(jsonResponse({ threads: [], profile: null }))
    })
    session("A")
    const { result, rerender } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.messages[0]?.content).toBe("A private text"))
    let pending!: Promise<void>
    act(() => { pending = result.current.deleteAllThreads() })
    await waitFor(() => expect(complete).toBeDefined())
    session("B")
    rerender()
    await waitFor(() => expect(result.current.messages[0]?.content).toBe("B private text"))
    await act(async () => {
      complete!(jsonResponse({ ok: true }))
      await expect(pending).rejects.toThrow("Account changed")
    })
    expect(result.current.messages[0]?.content).toBe("B private text")
    expect(localStorage.getItem(chatStorageKeys("account:B").threads)).toContain("B private text")
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input) === "/api/memory?all=1")).toBe(false)
  })

  it("bounds the document cache and discards a response from the previous account", async () => {
    for (let index = 0; index < 40; index++) setCachedDocument(`doc-${index}`, "cached")
    expect(getCachedDocument("doc-0")).toBeUndefined()
    expect(getCachedDocument("doc-39")).toBe("cached")

    let resolveResponse: (response: Response) => void = () => {}
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { resolveResponse = resolve })))
    const request = prefetchDocumentContent("previous-account")
    clearDocumentCache()
    resolveResponse(jsonResponse({ content: "private document" }))
    await expect(request).rejects.toMatchObject({ name: "AbortError" })
    expect(getCachedDocument("previous-account")).toBeUndefined()
    expect(getCachedDocument("doc-39")).toBeUndefined()
  })
})
