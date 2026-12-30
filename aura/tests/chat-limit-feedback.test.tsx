import { act, fireEvent, renderHook, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"
import { Message } from "../components/features/chat-ui/Message"
import { useAuraChat } from "../hooks/use-aura-chat"
import { renderWithDocumentViewer } from "./helpers/dom-utils"
import { jsonResponse, mockSessionValue, sseResponse } from "./helpers/test-utils"

vi.mock("next-auth/react", () => ({
  useSession: vi.fn(),
}))

describe("limit error feedback, retry actions, and direct Add API Key button", () => {
  it("renders direct Add / Update API Key link on key_limit errors", () => {
    renderWithDocumentViewer(
      <Message
        message={{
          role: "assistant",
          content:
            "Your Groq API key hit its Tokens Per Day (TPD) limit (Limit: 100,000, Used: 99,500, Requested: 1,200). Retry in 9m.",
          is_error: true,
          error_code: "RAG_PIPELINE_ERROR",
          limit_type: "key_limit",
          error_action: "add_api_key",
          timestamp: 1,
        }}
      />,
    )

    const link = screen.getByRole("link", { name: /Add \/ Update API Key/i })
    expect(link).toHaveAttribute("href", "/settings/api-keys")
    expect(screen.getByText(/Tokens Per Day \(TPD\)/)).toBeInTheDocument()
  })

  it("renders direct Sign in link on key_limit errors for guests", () => {
    renderWithDocumentViewer(
      <Message
        message={{
          role: "assistant",
          content: "AURA's shared Groq service hit its Requests Per Minute (RPM) limit.",
          is_error: true,
          error_code: "RAG_PIPELINE_ERROR",
          limit_type: "key_limit",
          error_action: "sign_in",
          timestamp: 1,
        }}
      />,
    )

    const link = screen.getByRole("link", { name: /Sign in to Add API Key/i })
    expect(link).toHaveAttribute("href", "/login")
  })

  it("shows only exact token limit reason without Add Key button on token_limit errors", () => {
    renderWithDocumentViewer(
      <Message
        message={{
          role: "assistant",
          content:
            "Token limit exceeded (Groq TPM): this request needed 8,500 input/total tokens, which exceeds the 8,000 tokens-per-minute limit.",
          is_error: true,
          error_code: "RAG_PIPELINE_ERROR",
          limit_type: "token_limit",
          error_action: "add_api_key",
          timestamp: 1,
        }}
        onRegenerate={() => {}}
      />,
    )

    expect(screen.getByText(/8,500 input\/total tokens/)).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: /API Key/i })).toBeNull()
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })

  it("hides generic retry copy on auth_rejected errors while showing Add / Update API Key", () => {
    renderWithDocumentViewer(
      <Message
        message={{
          role: "assistant",
          content: "Your saved Groq API key was rejected by the provider (HTTP 401).",
          is_error: true,
          error_code: "RAG_PIPELINE_ERROR",
          limit_type: "auth_rejected",
          error_action: "add_api_key",
          timestamp: 1,
        }}
        onRegenerate={() => {}}
      />,
    )

    expect(screen.getByRole("link", { name: /Add \/ Update API Key/i })).toHaveAttribute(
      "href",
      "/settings/api-keys",
    )
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })

  it("offers a retry for a provider error code regardless of the answer wording", () => {
    const onRegenerate = vi.fn()
    const message = { role: "assistant" as const, content: "Partial answer", is_error: true, timestamp: 1 }
    const view = renderWithDocumentViewer(
      <Message message={{ ...message, error_code: "VLLM_TIMEOUT" }} onRegenerate={onRegenerate} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Try regenerating" }))
    expect(onRegenerate).toHaveBeenCalledOnce()
    view.rerender(
      <Message
        message={{ ...message, content: "I'm having trouble retrieving information.", error_code: "ACCESS_DENIED" }}
        onRegenerate={onRegenerate}
      />,
    )
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })
})

describe("useAuraChat SSE limit metadata", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    mockSessionValue(useSession, "student", { email: "202401226@dau.ac.in", erpId: "202401226" })
  })

  it.each([["groq", "Groq"], ["gemini", "Gemini"], ["cache", "Cached"], ["local", "Local"], ["mixed", "Groq + Gemini"]])(
    "shows the final %s label on the matching response",
    async (provider, label) => {
      vi.mocked(global.fetch).mockImplementation(async (input) =>
        String(input) === "/api/chat" ? sseResponse([
          { type: "text-delta", delta: "Answer" },
          { type: "answer-provider", provider },
        ]) : jsonResponse({ ok: true }),
      )
      const { result } = renderHook(() => useAuraChat())
      await act(async () => { await result.current.handleSendMessage("Question") })
      const assistant = result.current.messages[result.current.messages.length - 1]
      expect(assistant.answer_provider).toBe(provider)
      renderWithDocumentViewer(<Message message={assistant} />)
      expect(screen.getByText(label)).toBeInTheDocument()
    },
  )

  it.each([
    [
      "key_limit",
      "tpd",
      "Your Groq API key hit its Tokens Per Day (TPD) limit (Limit: 100,000, Used: 99,500).",
      "add_api_key",
    ],
    [
      "token_limit",
      "tpm_request_too_large",
      "Token limit exceeded (Groq TPM): this request needed 8,500 input/total tokens.",
      undefined,
    ],
  ] as const)(
    "maps SSE %s (%s) into assistant message metadata (expected action: %s)",
    async (limitType, limitKind, reason, expectedAction) => {
      vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
        if (String(input) === "/api/chat") {
          return sseResponse([
            { type: "text-delta", delta: reason },
            { type: "quota", remaining: 19, limit: 20, ownKey: true },
            { type: "error", code: "RAG_PIPELINE_ERROR", limitType, limitKind, action: "add_api_key", reason },
          ])
        }
        return jsonResponse({ ok: true })
      })

      const { result } = renderHook(() => useAuraChat())
      await act(async () => {
        await result.current.handleSendMessage("Give me academic calendar for 2026-27")
      })

      const assistant = result.current.messages[result.current.messages.length - 1]
      expect(assistant.is_error).toBe(true)
      expect(assistant.limit_type).toBe(limitType)
      expect(assistant.error_action).toBe(expectedAction)
    },
  )
})
