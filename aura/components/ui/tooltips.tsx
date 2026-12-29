"use client"

import { useEffect, useRef } from "react"

const WAIT_MS = 400

/** The name of a button that shows only a picture, or null if it already explains itself. */
function nameOf(target: EventTarget | null): { button: HTMLElement; name: string } | null {
  const button = target instanceof Element ? target.closest<HTMLElement>("button, a") : null
  const name = button?.getAttribute("aria-label")
  if (!button || !name || button.title || button.textContent?.trim()) return null
  return { button, name }
}

/**
 * Says what every picture-only button does, when the mouse rests on it or the keyboard reaches
 * it. The words are the button's own label, which screen readers already say, so this is hidden
 * from them. One for the whole app: a new button gets it without asking.
 */
export function Tooltips() {
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const tip = ref.current
    // The popover layer is what puts it above an open dialog.
    if (!tip?.showPopover) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let shownFor: HTMLElement | null = null

    const hide = () => {
      clearTimeout(timer)
      shownFor = null
      if (tip.matches(":popover-open")) tip.hidePopover()
    }
    const show = (event: Event, wait: number) => {
      const found = nameOf(event.target)
      if (found && found.button === shownFor) return
      hide()
      if (!found) return
      shownFor = found.button
      timer = setTimeout(() => {
        if (!found.button.isConnected) return
        tip.textContent = found.name
        tip.showPopover()
        const on = found.button.getBoundingClientRect()
        const { width, height } = tip.getBoundingClientRect()
        const below = on.bottom + 6
        tip.style.top = `${below + height > innerHeight ? on.top - height - 6 : below}px`
        tip.style.left = `${Math.max(8, Math.min(on.left + on.width / 2 - width / 2, innerWidth - width - 8))}px`
      }, wait)
    }
    const onOver = (event: PointerEvent) => { if (event.pointerType === "mouse") show(event, WAIT_MS) }
    const onFocus = (event: FocusEvent) => {
      if (event.target instanceof Element && event.target.matches(":focus-visible")) show(event, 0)
    }
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") hide() }

    document.addEventListener("pointerover", onOver)
    document.addEventListener("focusin", onFocus)
    document.addEventListener("focusout", hide)
    document.addEventListener("pointerdown", hide)
    document.addEventListener("keydown", onKey)
    window.addEventListener("scroll", hide, true)
    return () => {
      hide()
      document.removeEventListener("pointerover", onOver)
      document.removeEventListener("focusin", onFocus)
      document.removeEventListener("focusout", hide)
      document.removeEventListener("pointerdown", hide)
      document.removeEventListener("keydown", onKey)
      window.removeEventListener("scroll", hide, true)
    }
  }, [])

  return (
    <div ref={ref} popover="manual" aria-hidden
      className="pointer-events-none fixed inset-auto m-0 max-w-64 rounded-lg border border-border bg-popover px-2.5 py-1.5 text-xs font-medium text-popover-foreground shadow-md" />
  )
}
