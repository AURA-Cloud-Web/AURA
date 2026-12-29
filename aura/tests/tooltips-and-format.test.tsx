import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { Tooltips } from "@/components/ui/tooltips"
import { formatCount, formatDay, formatMoment } from "@/lib/format"

describe("dates and numbers", () => {
  it("read the same for everyone, in campus time", () => {
    // 20:00 in London is already the next day on campus.
    expect(formatDay("2026-12-17T20:00:00Z")).toBe("18 Dec 2026")
    expect(formatMoment("2026-12-17T20:00:05Z")).toMatch(/^18 Dec, 1:30:05\sam$/i)
    expect(formatDay("not a date")).toBe("")
    expect(formatCount(123456)).toBe("1,23,456")
  })
})

describe("tooltips", () => {
  const show = vi.fn()
  beforeEach(() => {
    vi.useFakeTimers()
    show.mockClear()
    Object.assign(HTMLElement.prototype, { showPopover: show, hidePopover: vi.fn() })
    const matches = Element.prototype.matches
    // jsdom has no popovers.
    vi.spyOn(Element.prototype, "matches").mockImplementation(function (this: Element, selector: string) {
      return selector === ":popover-open" ? false : matches.call(this, selector)
    })
    render(
      <>
        <button aria-label="Close menu"><svg data-testid="icon" /></button>
        <button aria-label="Save changes">Save</button>
        <button aria-label="Refresh" title="Refresh"><svg data-testid="titled" /></button>
        <Tooltips />
      </>,
    )
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.restoreAllMocks()
    delete (HTMLElement.prototype as { showPopover?: unknown }).showPopover
    delete (HTMLElement.prototype as { hidePopover?: unknown }).hidePopover
  })
  const rest = (el: Element, pointerType = "mouse") => {
    // jsdom drops pointerType from the event.
    const event = new MouseEvent("pointerover", { bubbles: true })
    Object.defineProperty(event, "pointerType", { value: pointerType })
    fireEvent(el, event)
    act(() => { vi.advanceTimersByTime(1000) })
  }

  it("name a picture-only button when the mouse rests on it", () => {
    rest(screen.getByTestId("icon"))
    expect(show).toHaveBeenCalledTimes(1)
    expect(screen.getByText("Close menu")).toBeInTheDocument()
  })

  it("stay away from buttons with words or a title, from touch, and after leaving", () => {
    rest(screen.getByText("Save"))
    rest(screen.getByTestId("titled"))
    rest(screen.getByTestId("icon"), "touch")
    const event = new MouseEvent("pointerover", { bubbles: true })
    Object.defineProperty(event, "pointerType", { value: "mouse" })
    fireEvent(screen.getByTestId("icon"), event)
    fireEvent.pointerDown(document.body)
    act(() => { vi.advanceTimersByTime(1000) })
    expect(show).not.toHaveBeenCalled()
  })
})
