import { fireEvent, render, screen } from "@testing-library/react"
import { expect, it, vi } from "vitest"
import { Message } from "../components/features/chat-ui/Message"
import { DocumentViewerProvider } from "../hooks/use-document-viewer"

it("offers a retry for a provider error code regardless of the answer wording", () => {
  const onRegenerate = vi.fn()
  const message = { role: "assistant" as const, content: "Partial answer", is_error: true, timestamp: 1 }
  const view = render(<Message message={{ ...message, error_code: "VLLM_TIMEOUT" }} onRegenerate={onRegenerate} />,
    { wrapper: DocumentViewerProvider })
  fireEvent.click(screen.getByRole("button", { name: "Try regenerating" }))
  expect(onRegenerate).toHaveBeenCalledOnce()
  view.rerender(<Message message={{ ...message, content: "I'm having trouble retrieving information.",
    error_code: "ACCESS_DENIED" }} onRegenerate={onRegenerate} />)
  expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
})
