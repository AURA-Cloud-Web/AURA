"use client"

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react"
import { createPortal } from "react-dom"
import Link from "next/link"
import { ChevronDown, ChevronRight, Sparkles } from "lucide-react"
import { cn } from "@/lib/utils"

/** Each item puts the start of a request in the message box for the student to finish. */
const FEEDBACK = [
  ["Review a course", "Post a course review for "],
  ["Review a course by professor", "Post a course review for Professor "],
  ["Review a professor", "Post a professor review for "],
  ["Review campus food", "Post a food review for "],
  ["Report a hostel issue", "Report a hostel issue in Wing "],
] as const

const TOP_RATED = [
  ["Dishes by cuisine", "Top 5 dishes by cuisine "],
  ["Dishes at a canteen", "Top 5 dishes at "],
  ["Courses", "Top 5 courses by rating"],
  ["Professors", "Top 5 professors by rating"],
] as const

/** Room the open menu needs before it prefers opening upward. */
const MENU_HEIGHT = 420

interface CampusPulseMenuProps {
  onPick: (prompt: string) => void
  /** Rankings are answered as questions, so they need a question left. */
  showTopRated: boolean
  disabled?: boolean
}

export function CampusPulseMenu({ onPick, showTopRated, disabled = false }: CampusPulseMenuProps) {
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState<
    { left: number; maxHeight: number } & ({ bottom: number } | { top: number }) | null
  >(null)
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const menuId = useId()

  // The docked composer scrolls, which would clip an absolutely placed menu,
  // so the menu is placed on the page next to the button: above it, or below
  // when there is more room there (a short phone screen), scrolling if needed.
  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const rect = buttonRef.current?.getBoundingClientRect()
      if (!rect) return
      const width = Math.min(288, window.innerWidth - 16)
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))
      const above = rect.top - 16
      const below = window.innerHeight - rect.bottom - 16
      setPosition(
        above >= MENU_HEIGHT || above >= below
          ? { left, maxHeight: above, bottom: window.innerHeight - rect.top + 8 }
          : { left, maxHeight: below, top: rect.bottom + 8 },
      )
    }
    place()
    window.addEventListener("resize", place)
    window.addEventListener("scroll", place, true)
    return () => {
      window.removeEventListener("resize", place)
      window.removeEventListener("scroll", place, true)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    menuRef.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus()
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false)
        buttonRef.current?.focus()
      }
    }
    document.addEventListener("pointerdown", onPointer)
    document.addEventListener("keydown", onKey)
    return () => {
      document.removeEventListener("pointerdown", onPointer)
      document.removeEventListener("keydown", onKey)
    }
  }, [open])

  const moveFocus = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return
    event.preventDefault()
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])
    const current = items.indexOf(document.activeElement as HTMLElement)
    const next = (current + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length
    items[next]?.focus()
  }

  const pick = (prompt: string) => {
    setOpen(false)
    onPick(prompt)
  }

  const item = (label: string, prompt: string) => (
    <button
      key={label}
      type="button"
      role="menuitem"
      tabIndex={-1}
      onClick={() => pick(prompt)}
      className="flex w-full items-center rounded-lg px-2.5 py-2 text-left text-sm text-foreground outline-none transition-colors hover:bg-accent focus-visible:bg-accent"
    >
      {label}
    </button>
  )

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((value) => !value)}
        className={cn(
          "inline-flex h-8 items-center gap-1.5 rounded-full border border-border px-2.5 text-xs font-medium text-aura-slate transition-colors",
          "hover:border-hover-line hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40 disabled:opacity-50",
          open && "border-hover-line bg-accent text-foreground",
        )}
      >
        <Sparkles className="size-3.5 text-primary" />
        Campus Pulse
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
      </button>
      {open && position
        ? createPortal(
            <div
              ref={menuRef}
              id={menuId}
              role="menu"
              aria-label="Campus Pulse"
              onKeyDown={moveFocus}
              style={position}
              className="fixed z-50 w-72 overflow-y-auto overscroll-contain max-w-[calc(100vw-1rem)] rounded-2xl border border-border bg-popover p-1.5 text-popover-foreground shadow-lg"
            >
              <Link
                href="/pulse"
                role="menuitem"
                tabIndex={-1}
                className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-sm font-semibold text-foreground outline-none transition-colors hover:bg-accent focus-visible:bg-accent"
              >
                See all reviews <ChevronRight className="size-4 text-quiet" aria-hidden="true" />
              </Link>
              <div className="mx-2 my-1.5 h-px bg-border" />
              <p className="px-2.5 pb-1 pt-1.5 text-2xs font-semibold text-quiet">
                Share anonymous feedback
              </p>
              {FEEDBACK.map(([label, prompt]) => item(label, prompt))}
              {showTopRated ? (
                <>
                  <div className="mx-2 my-1.5 h-px bg-border" />
                  <p className="px-2.5 pb-1 pt-1 text-2xs font-semibold text-quiet">
                    Top rated
                  </p>
                  {TOP_RATED.map(([label, prompt]) => item(label, prompt))}
                </>
              ) : null}
            </div>,
            document.body,
          )
        : null}
    </>
  )
}
