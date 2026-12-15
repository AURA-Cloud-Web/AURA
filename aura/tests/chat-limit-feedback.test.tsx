import { act, render, renderHook, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { useSession } from "next-auth/react"
import { Message } from "../components/features/chat-ui/Message"
import { DocumentViewerProvider } from "../hooks/use-document-viewer"
import { useAuraChat } from "../hooks/use-aura-chat"

vi.mock("next-auth/react", () => ({
  useSession: vi.fn(),
}))

function sseResponse(events: Record<string, unknown>[]): Response {
  const payload = `${events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")}data: [DONE]\n\n`
  return new Response(payload, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  })
}

describe("limit error feedback and direct Add API Key button", () => {
  it("renders direct Add / Update API Key link on key_limit errors", () => {
    render(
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
      { wrapper: DocumentViewerProvider },
    )

    const link = screen.getByRole("link", { name: /Add \/ Update API Key/i })
    expect(link).toHaveAttribute("href", "/settings/api-keys")
    expect(screen.getByText(/Tokens Per Day \(TPD\)/)).toBeInTheDocument()
  })

  it("renders direct Sign in link on key_limit errors for guests", () => {
    render(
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
      { wrapper: DocumentViewerProvider },
    )

    const link = screen.getByRole("link", { name: /Sign in to Add API Key/i })
    expect(link).toHaveAttribute("href", "/login")
  })

  it("shows only exact token limit reason without Add Key button on token_limit errors", () => {
    const onRegenerate = () => {}
    render(
      <Message
        message={{
          role: "assistant",
          content:
            "Token limit exceeded (Groq TPM): this request needed 8,500 input/total tokens, which exceeds the 8,000 tokens-per-minute limit.",
          is_error: true,
          error_code: "RAG_PIPELINE_ERROR",
          limit_type: "token_limit",
          // Even if stale metadata carried an action, token_limit never shows the key CTA.
          error_action: "add_api_key",
          timestamp: 1,
        }}
        onRegenerate={onRegenerate}
      />,
      { wrapper: DocumentViewerProvider },
    )

    expect(screen.getByText(/8,500 input\/total tokens/)).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: /API Key/i })).toBeNull()
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })

  it("hides generic retry copy on auth_rejected errors while showing Add / Update API Key", () => {
    render(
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
      { wrapper: DocumentViewerProvider },
    )

    expect(screen.getByRole("link", { name: /Add \/ Update API Key/i })).toHaveAttribute(
      "href",
      "/settings/api-keys",
    )
    expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
  })
})

describe("useAuraChat SSE limit metadata", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    global.fetch = vi.fn()
    vi.mocked(useSession).mockReturnValue({
      data: {
        user: { email: "202401226@dau.ac.in", role: "student", erpId: "202401226" },
        expires: "9999-12-31T23:59:59.999Z",
      },
      status: "authenticated",
      update: vi.fn(),
    })
  })

  it("attaches error_action and limit_type from SSE error events onto the assistant message", async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/chat") {
        return sseResponse([
          {
            type: "text-delta",
            delta: "Your Groq API key hit its Tokens Per Day (TPD) limit (Limit: 100,000, Used: 99,500).",
          },
          { type: "quota", remaining: 19, limit: 20, ownKey: true },
          {
            type: "error",
            code: "RAG_PIPELINE_ERROR",
            limitType: "key_limit",
            limitKind: "tpd",
            action: "add_api_key",
            reason: "Your Groq API key hit its Tokens Per Day (TPD) limit (Limit: 100,000, Used: 99,500).",
          },
        ])
      }
      return Response.json({ ok: true })
    })

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      await result.current.handleSendMessage("Give me academic calendar for 2026-27")
    })

    const assistant = result.current.messages[result.current.messages.length - 1]
    expect(assistant.is_error).toBe(true)
    expect(assistant.limit_type).toBe("key_limit")
    expect(assistant.error_action).toBe("add_api_key")
  })

  it("never sets error_action when SSE reports token_limit", async () => {
    vi.mocked(global.fetch).mockImplementation(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/chat") {
        return sseResponse([
          {
            type: "text-delta",
            delta: "Token limit exceeded (Groq TPM): this request needed 8,500 input/total tokens.",
          },
          { type: "quota", remaining: 19, limit: 20, ownKey: true },
          {
            type: "error",
            code: "RAG_PIPELINE_ERROR",
            limitType: "token_limit",
            limitKind: "tpm_request_too_large",
            action: "add_api_key",
            reason: "Token limit exceeded (Groq TPM): this request needed 8,500 input/total tokens.",
          },
        ])
      }
      return Response.json({ ok: true })
    })

    const { result } = renderHook(() => useAuraChat())
    await act(async () => {
      await result.current.handleSendMessage("Give me academic calendar for 2026-27")
    })

    const assistant = result.current.messages[result.current.messages.length - 1]
    expect(assistant.is_error).toBe(true)
    expect(assistant.limit_type).toBe("token_limit")
    expect(assistant.error_action).toBeUndefined()
  })
})
