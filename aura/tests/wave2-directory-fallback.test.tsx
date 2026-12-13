import { render, screen } from "@testing-library/react"
import { expect, it } from "vitest"
import { Message } from "../components/features/chat-ui/Message"
import { DocumentViewerProvider } from "../hooks/use-document-viewer"

it("renders the directory follow-up in a source-free assistant response", () => {
  const answer = "I couldn't find a matching university directory entry. Could you share the person's department, course, or club?"
  render(<Message message={{ role: "assistant", content: answer, timestamp: 1 }} />,
    { wrapper: DocumentViewerProvider })
  expect(screen.getByText(answer)).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Try regenerating" })).toBeNull()
})
