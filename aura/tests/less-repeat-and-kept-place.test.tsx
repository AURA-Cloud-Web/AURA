import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { MessageList } from "@/components/features/chat-ui/MessageList"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { useTimetable } from "@/hooks/use-timetable"
import type { ChatMessage } from "@/lib/chat-types"
import { jsonResponse, mockSessionValue } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

beforeEach(() => {
  localStorage.clear()
  global.fetch = vi.fn(async () => jsonResponse({}))
  // jsdom has no layout: every scrolling box is 500 tall with 2,000 of content.
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(2000)
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(500)
  Element.prototype.scrollIntoView = vi.fn()
})
afterEach(() => vi.restoreAllMocks())

const callsTo = (path: string) => vi.mocked(global.fetch).mock.calls.filter(([url]) => String(url) === path).length

it("asks for the timetable once when people switch windows back and forth", async () => {
  const start = Date.now()
  const clock = vi.spyOn(Date, "now").mockReturnValue(start)
  const { result } = renderHook(() => useTimetable())
  await waitFor(() => expect(result.current.loading).toBe(false))
  const focus = () => act(async () => { window.dispatchEvent(new Event("focus")) })

  await focus()
  expect(callsTo("/api/timetable/me")).toBe(1)
  clock.mockReturnValue(start + 11_000)
  await focus()
  await focus()
  expect(callsTo("/api/timetable/me")).toBe(2)
})

it("doesn't ask for the question limit again when the session is only renewed", async () => {
  mockSessionValue(useSession, "student")
  const { rerender } = renderHook(() => useAuraChat())
  await waitFor(() => expect(callsTo("/api/settings/llm-keys")).toBe(1))
  mockSessionValue(useSession, "student")
  await act(async () => rerender())
  expect(callsTo("/api/settings/llm-keys")).toBe(1)
})

const messages: ChatMessage[] = [{ role: "user", content: "Hi" }, { role: "assistant", content: "Hello" }]
const chat = (threadId: string) => (
  <div data-testid="box" key={threadId}>
    <MessageList threadId={threadId} messages={messages} loading={false} activeCitations={[]}
      onRegenerate={vi.fn()} onCalendarSyncConfirm={vi.fn()} />
  </div>
)

it("reopens a chat where the person was reading, and at its end if they had reached it", () => {
  const { rerender } = render(chat("a"))
  const scrollTo = (top: number) => {
    const box = screen.getByTestId("box")
    box.scrollTop = top
    fireEvent.scroll(box)
  }
  scrollTo(300)
  rerender(chat("b"))
  expect(screen.getByTestId("box").scrollTop).toBe(0)

  vi.mocked(Element.prototype.scrollIntoView).mockClear()
  rerender(chat("a"))
  expect(screen.getByTestId("box").scrollTop).toBe(300)
  expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled()

  scrollTo(1500)
  rerender(chat("b"))
  rerender(chat("a"))
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled()
})

it("brings a page back to its place on Back, and to the top from a link", () => {
  const open = () => render(<WorkspaceShell section="settings" title="Settings">Long page</WorkspaceShell>)
  const main = () => screen.getByRole("main")
  const first = open()
  main().scrollTop = 400
  fireEvent.scroll(main())
  first.unmount()

  window.dispatchEvent(new PopStateEvent("popstate"))
  const back = open()
  expect(main().scrollTop).toBe(400)
  back.unmount()

  open()
  expect(main().scrollTop).toBe(0)
})
