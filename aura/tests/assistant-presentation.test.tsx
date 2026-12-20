import { fireEvent, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { Message } from "../components/features/chat-ui/Message"
import { StreamingIndicator } from "../components/features/chat-ui/StreamingIndicator"
import { Composer } from "../components/features/chat-ui/Composer"
import { EmptyState } from "../components/features/chat-ui/EmptyState"
import { lineLabel } from "../components/ui/source-reference"
import { renderWithDocumentViewer } from "./helpers/dom-utils"
import { stubDomEnvironment } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({
  useSession: () => ({ data: null, status: "unauthenticated" }),
}))

describe("Assistant chat presentation", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    stubDomEnvironment()
  })

  it("does not claim a retrieval stage after a timer elapses", () => {
    vi.useFakeTimers()
    try {
      const view = renderWithDocumentViewer(<StreamingIndicator />)
      vi.advanceTimersByTime(15_000)
      expect(screen.getByRole("status")).toHaveTextContent("Waiting for AURA")
      view.rerender(<StreamingIndicator thinkingStep="Checking conflicts…" />)
      expect(screen.getByRole("status")).toHaveTextContent("Checking conflicts…")
    } finally {
      vi.useRealTimers()
    }
  })

  it.each([
    [{ startLine: 12 }, "Line 12"],
    [{ startLine: 2, endLine: 5 }, "Lines 2–5"],
    [{ startLine: 0 }, null],
    [{ startLine: 8, endLine: 3 }, null],
    [{ startLine: 1.5 }, null],
  ])("only labels valid ranges returned by the document service: %j -> %s", (input, expected) => {
    expect(lineLabel(input)).toBe(expected)
  })

  it("leaves unknown references as text and hides evidence on errors", () => {
    const message = {
      role: "assistant" as const,
      content: "Details [1] and [2]",
      citations: [{ file: "https://www.dau.ac.in/", title: "DAU" }],
    }
    const view = renderWithDocumentViewer(<Message message={message} />)
    const links = screen.getAllByRole("link")
    expect(links).toHaveLength(2)
    for (const link of links) {
      expect(link).toHaveAccessibleName(/View source\s*1.*DAU/)
      expect(link).toHaveAttribute("href", message.citations[0].file)
    }
    expect(screen.getByText(/and \[2\]/)).toBeVisible()
    view.rerender(<Message message={{ ...message, is_error: true }} />)
    expect(screen.queryByRole("link")).toBeNull()
    expect(screen.queryByRole("region", { name: "Sources" })).toBeNull()
  })

  it("renders the directory follow-up in a source-free assistant response", () => {
    const answer = "I couldn't find a matching university directory entry. Could you share the person's department, course, or club?"
    renderWithDocumentViewer(<Message message={{ role: "assistant", content: answer, timestamp: 1 }} />)
    expect(screen.getByText(answer)).toBeTruthy()
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })

  it("does not submit Enter while composing text or transcribing audio", () => {
    const props = {
      inputText: "Question", setInputText: vi.fn(), loading: false, isRecording: false,
      isTranscribing: false, onSend: vi.fn(), onMicClick: vi.fn(),
    }
    const view = renderWithDocumentViewer(<Composer {...props} />)
    const input = screen.getByLabelText("Message AURA")
    fireEvent.keyDown(input, { key: "Enter", isComposing: true })
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true })
    view.rerender(<Composer {...props} isTranscribing />)
    fireEvent.keyDown(input, { key: "Enter" })
    expect(props.onSend).not.toHaveBeenCalled()
  })

  it("applies the thinking glow wrapper on Composer only while loading", () => {
    const props = {
      inputText: "", setInputText: vi.fn(), loading: false, isRecording: false,
      isTranscribing: false, onSend: vi.fn(), onMicClick: vi.fn(),
    }
    const view = renderWithDocumentViewer(<Composer {...props} />)
    const wrap = view.container.querySelector(".composer-thinking-wrap")
    expect(wrap).not.toBeNull()
    expect(wrap).not.toHaveClass("is-thinking")

    view.rerender(<Composer {...props} loading />)
    expect(wrap).toHaveClass("is-thinking")
  })

  it("renders all starter prompt cards cleanly in EmptyState", () => {
    renderWithDocumentViewer(<EmptyState onSelectPrompt={vi.fn()} />)
    expect(screen.getByText("What programs does DAU offer?")).toBeInTheDocument()
    expect(screen.getByText("Tell me about campus hostel facilities.")).toBeInTheDocument()
    expect(screen.getByText("What scholarships are available?")).toBeInTheDocument()
  })
})
