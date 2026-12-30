import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { useSession } from "next-auth/react"
import { toast, Toaster } from "sonner"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { SharedEventsPanel } from "@/components/features/dashboard/SharedEventsPanel"
import { TimetableEditModal } from "@/components/features/dashboard/TimetableEditModal"
import { useAuraChat } from "@/hooks/use-aura-chat"
import { chatStorageKeys } from "@/lib/auth/chat-storage"
import { jsonResponse, mockSessionValue } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({ useSession: vi.fn() }))

const undo = async () => {
  const button = await screen.findByRole("button", { name: "Undo" })
  await act(async () => { fireEvent.click(button) })
}

beforeEach(() => {
  vi.clearAllMocks()
  toast.dismiss() // sonner shows a new Toaster what the last test left open
  localStorage.clear()
  global.fetch = vi.fn(async () => jsonResponse({}))
})

describe("field errors", () => {
  it("names each field that needs fixing, moves to the first, and lets go once it is edited", async () => {
    render(<SharedEventsPanel allowCreateOverride />)
    fireEvent.click(await screen.findByRole("button", { name: /Create event/ }))
    fireEvent.change(screen.getByLabelText("Start time"), { target: { value: "16:00" } })
    fireEvent.change(screen.getByLabelText("End time"), { target: { value: "15:00" } })
    fireEvent.click(screen.getByRole("button", { name: "Publish event" }))

    const title = screen.getByLabelText("Event title")
    expect(title).toHaveFocus()
    expect(title).toHaveAccessibleDescription("Give the event a title.")
    expect(screen.getByLabelText("Event date")).toHaveAccessibleDescription("Pick a date.")
    expect(screen.getByLabelText("End time")).toHaveAccessibleDescription("End time must be after start time.")
    expect(vi.mocked(global.fetch).mock.calls.some(([, init]) => init?.method === "POST")).toBe(false)

    fireEvent.change(title, { target: { value: "AI Seminar" } })
    expect(title).not.toHaveAttribute("aria-invalid")
    expect(screen.queryByText("Give the event a title.")).not.toBeInTheDocument()
    expect(screen.getByLabelText("Event date")).toBeInvalid()
  })
})

describe("undo", () => {
  const messages = [
    { id: "1", role: "user", content: "When is the add/drop deadline?" },
    { id: "2", role: "assistant", content: "Friday." },
  ]

  async function openChat() {
    mockSessionValue(useSession, null)
    const keys = chatStorageKeys("anonymous")
    localStorage.setItem(keys.threads, JSON.stringify([
      { id: "kept", title: "Kept", messages, updatedAt: 1 },
      { id: "slip", title: "Slip", messages, updatedAt: 2 },
    ]))
    localStorage.setItem(keys.active, "slip")
    render(<Toaster />)
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.activeThreadId).toBe("slip"))
    return result
  }

  it("brings back a deleted chat and reopens it", async () => {
    const chat = await openChat()
    act(() => chat.current.deleteThread("slip"))
    expect(chat.current.threads.map((t) => t.id)).toEqual(["kept"])
    expect(chat.current.activeThreadId).toBe("kept")

    await undo()
    expect(chat.current.threads.map((t) => t.id)).toEqual(["slip", "kept"])
    expect(chat.current.activeThreadId).toBe("slip")
    expect(chat.current.messages.map((m) => m.content)).toEqual(messages.map((m) => m.content))
  })

  it("brings back a cleared chat", async () => {
    const chat = await openChat()
    act(() => chat.current.handleClearChat())
    expect(chat.current.messages).toEqual([])

    await undo()
    expect(chat.current.messages.map((m) => m.content)).toEqual(messages.map((m) => m.content))
  })

  it("takes back the timetable change that was just made", async () => {
    const calls: string[] = []
    vi.mocked(global.fetch).mockImplementation(async (url, init) => {
      calls.push(`${init?.method} ${url}`)
      return jsonResponse({ timetable: [], change_id: "c1" })
    })
    const onUndone = vi.fn()
    render(<>
      <Toaster />
      <TimetableEditModal mode="add" defaultDay="Friday" onClose={vi.fn()} onSaved={vi.fn()} onUndone={onUndone} />
    </>)
    fireEvent.click(screen.getByRole("button", { name: "Add class" }))
    expect(screen.getByLabelText("Start time")).toHaveFocus()
    expect(calls).toEqual([])

    fireEvent.change(screen.getByLabelText("Start time"), { target: { value: "16:00" } })
    fireEvent.change(screen.getByLabelText("End time"), { target: { value: "17:00" } })
    fireEvent.change(screen.getByLabelText("Course name"), { target: { value: "Doubt Session" } })
    fireEvent.click(screen.getByRole("button", { name: "Add class" }))
    await undo()
    await waitFor(() => expect(onUndone).toHaveBeenCalled())
    expect(calls).toEqual(["POST /api/timetable/changes", "DELETE /api/timetable/changes/c1"])
  })
})

it("warns on dismiss and reload only while a class edit is unsaved", () => {
  const close = vi.fn()
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false)
  try {
    render(<TimetableEditModal mode="add" onClose={close} onSaved={vi.fn()} onUndone={vi.fn()} />)
    const input = screen.getByLabelText("Course name")
    fireEvent.change(input, { target: { value: "Calculus" } })
    fireEvent.click(screen.getByRole("button", { name: "Close" }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(close).not.toHaveBeenCalled()
    expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(false)
    fireEvent.change(input, { target: { value: "" } })
    expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(true)
    fireEvent.click(screen.getByRole("button", { name: "Close" }))
    expect(close).toHaveBeenCalledOnce()
  } finally {
    confirm.mockRestore()
  }
})
