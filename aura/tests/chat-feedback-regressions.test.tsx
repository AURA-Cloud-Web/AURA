import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"

import { Composer } from "../components/features/chat-ui/Composer"
import { ChatShell } from "../components/features/chat-ui/ChatShell"
import { FacultyCalendarDashboard } from "../components/features/dashboard/FacultyCalendarDashboard"
import { ProfileModal } from "../components/features/chat-ui/ProfileModal"
import { Sidebar } from "../components/features/chat-ui/Sidebar"
import { useAuraChat } from "../hooks/use-aura-chat"
import { chatStorageKeys } from "../lib/auth/chat-storage"
import { jsonResponse, mockSessionValue, sseResponse, stubDomEnvironment } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({
  useSession: vi.fn(),
}))

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

const NAME_PROMPT =
  "Welcome to DAU! I noticed you haven't set your preferred name yet. What would you like me to call you?"

function mockSession(role: "student" | "faculty" | null) {
  mockSessionValue(
    useSession,
    role,
    role ? { email: `${role}@dau.ac.in`, erpId: role === "faculty" ? "FAC001" : "202300001", department: "ICT" } : {},
  )
}

describe("chat feedback regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    stubDomEnvironment()
  })

  it("lets a guest close the welcome dialog and keeps it closed on the next visit", async () => {
    mockSessionValue(useSession, "guest", { email: null, erpId: "GUEST-1" })
    const view = render(<ChatShell />)
    const welcome = await screen.findByRole("dialog", { name: "Get the most out of AURA" })
    expect(screen.getByRole("link", { name: "Sign in with DAU" })).toHaveAttribute("href", "/login")
    fireEvent(welcome, new Event("cancel", { cancelable: true }))
    expect(welcome).not.toBeInTheDocument()
    view.unmount()

    render(<ChatShell />)
    await waitFor(() => expect(screen.getByLabelText("Message AURA")).toBeEnabled())
    expect(screen.queryByRole("dialog", { name: "Get the most out of AURA" })).toBeNull()
  })

  it("reopens the conversation without asking for a name on every mount", async () => {
    mockSession("student")
    localStorage.setItem(
      chatStorageKeys("account:202300001").threads,
      JSON.stringify([
        {
          id: "existing-chat",
          title: "Existing chat",
          updatedAt: 200,
          messages: [{ role: "user", content: "Earlier question", timestamp: 200 }],
        },
      ]),
    )

    for (let visit = 0; visit < 2; visit++) {
      const view = render(<ChatShell />)
      expect(await screen.findByText("Earlier question")).toBeInTheDocument()
      expect(screen.queryByText(NAME_PROMPT)).toBeNull()
      expect(screen.queryByRole("dialog", { name: "Get the most out of AURA" })).toBeNull()
      const keys = chatStorageKeys("account:202300001")
      expect(localStorage.getItem(keys.active)).toBe("existing-chat")
      expect(JSON.parse(localStorage.getItem(keys.threads)!)).toHaveLength(1)
      view.unmount()
    }
  })

  it("restores the selected conversation after hydration", async () => {
    mockSession(null)
    localStorage.setItem(
      chatStorageKeys("anonymous").threads,
      JSON.stringify([
        {
          id: "newer",
          title: "Newer chat",
          updatedAt: 200,
          messages: [{ role: "user", content: "newer", timestamp: 200 }],
        },
        {
          id: "selected",
          title: "Selected chat",
          updatedAt: 100,
          messages: [{ role: "user", content: "keep me open", timestamp: 100 }],
        },
      ]),
    )
    localStorage.setItem(chatStorageKeys("anonymous").active, "selected")

    const { result } = renderHook(() => useAuraChat())

    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    expect(result.current.activeThreadId).toBe("selected")
    expect(result.current.messages[0]?.content).toBe("keep me open")
  })

  it("ignores an active greeting-only thread and restores the latest real chat", async () => {
    mockSession(null)
    localStorage.setItem(
      chatStorageKeys("anonymous").threads,
      JSON.stringify([
        {
          id: "current",
          title: "Current chat",
          updatedAt: 200,
          messages: [{ role: "user", content: "current", timestamp: 200 }],
        },
        {
          id: "welcome",
          title: "Welcome to AURA",
          updatedAt: 100,
          messages: [{ role: "assistant", content: NAME_PROMPT, timestamp: 100 }],
        },
      ]),
    )

    localStorage.setItem(chatStorageKeys("anonymous").active, "welcome")
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    expect(result.current.threads).toHaveLength(1)
    expect(result.current.activeThreadId).toBe("current")
  })

  it("leaves an unnamed account empty until its first message", async () => {
    mockSession("student")
    vi.mocked(global.fetch).mockImplementation(async () => jsonResponse({ threads: [] }))
    const keys = chatStorageKeys("account:202300001")
    for (let visit = 0; visit < 2; visit++) {
      const view = render(<ChatShell />)
      await waitFor(() => expect(localStorage.getItem(keys.threads)).toBe("[]"))
      expect(screen.queryByText(NAME_PROMPT)).toBeNull()
      expect(screen.queryByText("Welcome to AURA")).toBeNull()
      view.unmount()
    }
  })

  it("keeps a saved name and creates just one conversation on the first send", async () => {
    mockSession("student")
    vi.mocked(global.fetch).mockImplementation(async url =>
      url === "/api/chat"
        ? sseResponse([{ type: "text-delta", delta: "Here are the hours." }])
        : jsonResponse({ threads: [] }))
    const first = renderHook(() => useAuraChat())
    await waitFor(() => expect(first.result.current.hasHydrated).toBe(true))
    await act(async () => first.result.current.saveProfile({
      name: "Sam", program: "", year: "", interests: "",
    }))
    expect(first.result.current.threads).toHaveLength(0)
    await act(async () => first.result.current.handleSendMessage("Library hours?"))
    const id = first.result.current.activeThreadId
    expect(id).toBeTruthy()
    first.unmount()

    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    expect(result.current.studentProfile.name).toBe("Sam")
    expect(result.current.threads).toHaveLength(1)
    expect(result.current.threads[0].title).toBe("Library hours?")
    expect(result.current.activeThreadId).toBe(id)
    expect(result.current.messages[0].role).toBe("user")
  })

  it("repairs server welcome titles and keeps replies and summary offsets on reload", async () => {
    mockSession("student")
    const prompt = { role: "assistant", content: NAME_PROMPT, timestamp: 1 }
    const history = [
      { id: "empty", title: "Welcome to AURA", messages: [prompt], updatedAt: 20 },
      {
        id: "real", title: NAME_PROMPT.slice(0, 40) + "…", updatedAt: 10,
        summary: "Prior context", summaryTurnCount: 2,
        messages: [prompt, { role: "user", content: "Library hours?" }, { role: "assistant", content: "Open today" }],
      },
    ]
    vi.mocked(global.fetch).mockImplementation(async () => jsonResponse({ threads: history }))
    const keys = chatStorageKeys("account:202300001")
    for (let visit = 0; visit < 2; visit++) {
      const { result, unmount } = renderHook(() => useAuraChat())
      await waitFor(() => expect(result.current.activeThreadId).toBe("real"))
      expect(result.current.threads).toHaveLength(1)
      expect(result.current.threads[0].title).toBe("Library hours?")
      expect(result.current.messages.map(m => m.content)).toEqual(["Library hours?", "Open today"])
      expect(JSON.parse(localStorage.getItem(keys.threads)!)[0]).toMatchObject({
        summaryTurnCount: 1, summary: "Prior context",
      })
      unmount()
    }
  })

  it("keeps an explicit New chat blank when history arrives late", async () => {
    mockSession("student")
    let resolveHistory!: (value: Response) => void
    const pending = new Promise<Response>(resolve => { resolveHistory = resolve })
    vi.mocked(global.fetch).mockImplementation(async url =>
      url === "/api/auth/history" ? pending : Response.json({}))
    const { result } = renderHook(() => useAuraChat())
    await waitFor(() => expect(result.current.hasHydrated).toBe(true))
    act(() => result.current.startNewChat())
    await act(async () => resolveHistory(Response.json({ threads: [{
      id: "saved", title: "Earlier", messages: [{ role: "user", content: "Earlier" }],
    }] })))
    await waitFor(() => expect(result.current.threads).toHaveLength(1))
    expect(result.current.activeThreadId).toBeNull()
    expect(result.current.messages).toEqual([])
  })

  it("clears citations when the next answer has no source", async () => {
    mockSession(null)
    vi.mocked(global.fetch)
      .mockResolvedValueOnce(
        sseResponse([
          { type: "text-delta", delta: "Grounded answer" },
          { type: "citations", citations: [{ file: "https://dau.ac.in/policy", title: "Policy" }] },
          { type: "quota", remaining: 9 },
        ]),
      )
      .mockResolvedValueOnce(
        sseResponse([
          { type: "text-delta", delta: "Answer without a source" },
          { type: "quota", remaining: 8 },
        ]),
      )

    const { result } = renderHook(() => useAuraChat())

    await act(async () => {
      await result.current.handleSendMessage("First question")
    })
    expect(result.current.activeCitations).toHaveLength(1)

    await act(async () => {
      await result.current.handleSendMessage("Second question")
    })
    expect(result.current.activeCitations).toEqual([])
  })
})

describe("faculty chat presentation", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockSession("faculty")
  })

  it("uses the Ask AURA faculty prompt and a mobile-safe input size", () => {
    render(
      <Composer
        inputText=""
        setInputText={vi.fn()}
        loading={false}
        isRecording={false}
        isTranscribing={false}
        onSend={vi.fn()}
        onMicClick={vi.fn()}
      />,
    )

    const input = screen.getByLabelText("Message AURA")
    expect(input).toHaveAttribute("placeholder", "Ask AURA anything about DAU…")
    expect(input).toHaveAttribute("enterkeyhint", "send")
    expect(input).toHaveClass("text-base")
    expect(input).toHaveClass("caret-aura-cobalt")
  })

  it("hides student-only and department fields from the faculty profile", () => {
    render(
      <ProfileModal
        open
        onClose={vi.fn()}
        profile={{ name: "", program: "", year: "", interests: "" }}
        onSave={vi.fn().mockResolvedValue(undefined)}
      />,
    )

    expect(screen.queryByText("Department")).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Program")).not.toBeInTheDocument()
    expect(screen.queryByLabelText("Year")).not.toBeInTheDocument()
    expect(screen.getByLabelText("Name")).toBeInTheDocument()
    expect(screen.getByLabelText("Interests")).toBeInTheDocument()
  })

  it("does not show a department in the faculty sidebar account summary", () => {
    render(
      <Sidebar
        threads={[]}
        activeThreadId={null}
        onSelectThread={vi.fn()}
        onNewChat={vi.fn()}
        onDeleteThread={vi.fn()}
        onDeleteAll={vi.fn()}
        onOpenProfile={vi.fn()}
        onOpenBugReport={vi.fn()}
        studentProfile={{ name: "Prof. User", program: "", year: "", interests: "" }}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        collapsed={false}
        onCollapse={vi.fn()}
      />,
    )

    expect(screen.queryByText("ICT")).not.toBeInTheDocument()
  })

  it("labels the faculty dashboard without a department", () => {
    global.fetch = vi.fn().mockResolvedValue(Response.json({ timetable: [] }))

    render(<FacultyCalendarDashboard userName="User" onSelectPrompt={vi.fn()} />)

    expect(screen.getByText("Your classes, requests and office hours")).toBeInTheDocument()
    expect(screen.queryByText("Information & Communication Technology")).not.toBeInTheDocument()
  })
})

describe("Campus Pulse contribution quota", () => {
  it("shows course and instructor entry points for enabled students and lets them edit before sending", () => {
    mockSession("student")
    const props = {
      inputText: "", setInputText: vi.fn(), loading: false, isRecording: false,
      isTranscribing: false, onSend: vi.fn(), onMicClick: vi.fn(),
    }
    const { rerender } = render(<Composer {...props} />)
    expect(screen.queryByRole("button", { name: /Campus Pulse/ })).toBeNull()
    rerender(<Composer {...props} campusPulseEnabled />)
    fireEvent.click(screen.getByRole("button", { name: /Campus Pulse/ }))
    fireEvent.click(screen.getByRole("menuitem", { name: "Review a course" }))
    expect(props.setInputText).toHaveBeenCalledWith("Post a course review for ")
    expect(screen.queryByRole("menu")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /Campus Pulse/ }))
    fireEvent.click(screen.getByRole("menuitem", { name: "Review a course by professor" }))
    expect(props.setInputText).toHaveBeenCalledWith("Post a course review for Professor ")
    expect(props.onSend).not.toHaveBeenCalled()
  })

  it("lets a signed-in student submit feedback at zero free questions when Pulse is enabled", () => {
    mockSession("student")
    const onSend = vi.fn()
    const props = {
      inputText: "Post an IT314 review: 4/5",
      setInputText: vi.fn(), loading: false, isRecording: false, isTranscribing: false,
      onSend, onMicClick: vi.fn(), remainingQuota: 0,
    }
    const { rerender } = render(<Composer {...props} />)
    expect(screen.queryByLabelText("Message AURA")).toBeNull()
    rerender(<Composer {...props} campusPulseEnabled />)
    fireEvent.keyDown(screen.getByLabelText("Message AURA"), { key: "Enter" })
    expect(onSend).toHaveBeenCalledWith(props.inputText)
  })
})


it("inserts food and hostel Campus Pulse prompts for students without sending them", () => {
  mockSession("student")
  const setInputText = vi.fn()
  const onSend = vi.fn()
  render(
    <Composer inputText="" setInputText={setInputText} loading={false} isRecording={false}
      isTranscribing={false} campusPulseEnabled onSend={onSend} onMicClick={vi.fn()} />,
  )

  const choose = (name: string) => {
    fireEvent.click(screen.getByRole("button", { name: /Campus Pulse/ }))
    fireEvent.click(screen.getByRole("menuitem", { name }))
  }
  choose("Review campus food")
  expect(setInputText).toHaveBeenLastCalledWith("Post a food review for ")
  choose("Report a hostel issue")
  expect(setInputText).toHaveBeenLastCalledWith("Report a hostel issue in Wing ")
  choose("Review a professor")
  expect(setInputText).toHaveBeenLastCalledWith("Post a professor review for ")
  choose("Dishes at a canteen")
  expect(setInputText).toHaveBeenLastCalledWith("Top 5 dishes at ")
  choose("Professors")
  expect(setInputText).toHaveBeenLastCalledWith("Top 5 professors by rating")
  expect(onSend).not.toHaveBeenCalled()
})

it("keeps Campus Pulse out of the way: one button, closed by Escape, no rankings without questions", () => {
  mockSession("student")
  const props = {
    inputText: "", setInputText: vi.fn(), loading: false, isRecording: false,
    isTranscribing: false, onSend: vi.fn(), onMicClick: vi.fn(), campusPulseEnabled: true,
  }
  const { rerender } = render(<Composer {...props} remainingQuota={12} />)
  expect(screen.queryByRole("menuitem")).toBeNull()
  expect(screen.queryByText("12 messages left")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: /Campus Pulse/ }))
  expect(screen.getByRole("menuitem", { name: "Courses" })).toBeInTheDocument()
  fireEvent.keyDown(document, { key: "Escape" })
  expect(screen.queryByRole("menu")).toBeNull()

  rerender(<Composer {...props} remainingQuota={0} />)
  fireEvent.click(screen.getByRole("button", { name: /Campus Pulse/ }))
  expect(screen.getByRole("menuitem", { name: "Review a course" })).toBeInTheDocument()
  expect(screen.queryByRole("menuitem", { name: "Courses" })).toBeNull()
})
