"use client"

import { useEffect, useState } from "react"
import dynamic from "next/dynamic"
import { usePathname } from "next/navigation"
import { Search } from "lucide-react"

const CommandPalette = dynamic(() => import("./CommandPalette").then((mod) => mod.CommandPalette), { ssr: false })
const OPEN = "aura:command-palette"

/** Opens the palette on Ctrl+K or Cmd+K, and from <CommandPaletteButton />. */
export function CommandPaletteHost() {
  const pathname = usePathname()
  const [open, setOpen] = useState(false)
  // Someone who still has to sign in has nowhere to go.
  const available = pathname !== "/login" && pathname !== "/two-factor"

  useEffect(() => {
    if (!available) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "k" || !(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey) return
      event.preventDefault()
      setOpen((shown) => {
        // Not over another window, which may hold something half written.
        if (!shown && document.querySelector("dialog[open]")) return shown
        return !shown
      })
    }
    const onAsk = () => setOpen(true)
    window.addEventListener("keydown", onKey)
    window.addEventListener(OPEN, onAsk)
    return () => {
      window.removeEventListener("keydown", onKey)
      window.removeEventListener(OPEN, onAsk)
    }
  }, [available])

  return open && available ? <CommandPalette onClose={() => setOpen(false)} /> : null
}

export function CommandPaletteButton() {
  return (
    <button type="button" onClick={() => window.dispatchEvent(new Event(OPEN))}
      aria-label="Search and go to" title="Search and go to (Ctrl+K)" aria-keyshortcuts="Control+K Meta+K"
      className="hidden size-10 shrink-0 items-center justify-center rounded-full text-aura-slate transition-colors hover:bg-muted hover:text-foreground sm:inline-flex">
      <Search aria-hidden className="size-[18px]" />
    </button>
  )
}
