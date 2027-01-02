import { useState } from "react"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { draftKey, useDraft } from "@/lib/draft"
import { MoreOptions } from "@/components/ui/more-options"
import { WelcomeTour } from "@/components/features/chat-ui/WelcomeTour"
import { BugReportModal } from "@/components/features/chat-ui/BugReportModal"

let email = "a@dau.ac.in"
vi.mock("next-auth/react", () => ({ useSession: () => ({ data: { user: { email } }, status: "authenticated" }) }))

function Box({ name }: { name: string | null }) {
  const [text, setText] = useState("")
  useDraft(name, text, setText)
  return <input aria-label="box" value={text} onChange={(e) => setText(e.target.value)} />
}
const box = () => screen.getByLabelText<HTMLInputElement>("box")

beforeEach(() => {
  localStorage.clear()
  email = "a@dau.ac.in"
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true }
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false }
})
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })

describe("drafts", () => {
  it("come back after the page is closed, and go when the box is emptied", () => {
    const first = render(<Box name="k" />)
    fireEvent.change(box(), { target: { value: "half a question" } })
    first.unmount()
    const second = render(<Box name="k" />)
    expect(box().value).toBe("half a question")
    fireEvent.change(box(), { target: { value: "" } })
    second.unmount()
    render(<Box name="k" />)
    expect(box().value).toBe("")
    expect(localStorage.getItem("k")).toBeNull()
  })

  it("wait for a key, and never replace what is already typed", () => {
    localStorage.setItem("k", JSON.stringify({ text: "old", at: Date.now() }))
    const view = render(<Box name={null} />)
    expect(box().value).toBe("")
    fireEvent.change(box(), { target: { value: "new" } })
    view.rerender(<Box name="k" />)
    expect(box().value).toBe("new")
  })

  it("are dropped after a week, and anything unreadable counts as none", () => {
    localStorage.setItem("k", JSON.stringify({ text: "old", at: Date.now() - 8 * 86_400_000 }))
    localStorage.setItem("j", "{oops")
    render(<Box name="k" />)
    expect(box().value).toBe("")
    expect(localStorage.getItem("k")).toBeNull()
    cleanup()
    render(<Box name="j" />)
    expect(box().value).toBe("")
  })

  it("belong to one account", () => {
    expect(draftKey("a@dau.ac.in", "question")).not.toBe(draftKey("b@dau.ac.in", "question"))
  })
})

describe("bug report", () => {
  const field = () => screen.getByRole<HTMLTextAreaElement>("textbox", { hidden: true })

  it("keeps the words until they are sent, for that person only", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })))
    const onClose = vi.fn()
    const first = render(<BugReportModal open onClose={onClose} />)
    fireEvent.change(field(), { target: { value: "The timetable is empty" } })
    first.unmount()

    email = "b@dau.ac.in"
    const other = render(<BugReportModal open onClose={onClose} />)
    expect(field().value).toBe("")
    other.unmount()

    email = "a@dau.ac.in"
    const again = render(<BugReportModal open onClose={onClose} />)
    expect(field().value).toBe("The timetable is empty")
    expect(screen.getByText(/what you wrote earlier/)).toBeInTheDocument()
    fireEvent.submit(field().closest("form")!)
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    again.unmount()

    render(<BugReportModal open onClose={onClose} />)
    expect(field().value).toBe("")
  })
})

describe("more options", () => {
  it("opens by itself when something inside stops the form", () => {
    render(<form><MoreOptions label="Limits"><input aria-label="n" type="number" max={5} defaultValue={9} /></MoreOptions></form>)
    const details = screen.getByText("Limits").closest("details")!
    expect(details.open).toBe(false)
    screen.getByLabelText<HTMLInputElement>("n").checkValidity()
    expect(details.open).toBe(true)
  })
})

describe("tour", () => {
  it("is offered, never opened by itself, and not offered again once done", async () => {
    const view = render(<WelcomeTour scope="s" faculty={false} />)
    expect(screen.queryByRole("dialog", { hidden: true })).toBeNull()
    fireEvent.click(await screen.findByRole("button", { name: "Take a quick tour" }))
    for (let i = 0; i < 4; i++) fireEvent.click(screen.getByRole("button", { name: "Next", hidden: true }))
    expect(screen.getByText("Get AURA as an app")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Start asking", hidden: true }))
    expect(screen.queryByText("New to AURA?")).toBeNull()
    view.unmount()
    render(<WelcomeTour scope="s" faculty={false} />)
    expect(screen.queryByText("New to AURA?")).toBeNull()
  })

  it("can be turned down", async () => {
    render(<WelcomeTour scope="s" faculty />)
    fireEvent.click(await screen.findByRole("button", { name: "No thanks, hide the tour" }))
    expect(screen.queryByText("New to AURA?")).toBeNull()
  })
})
