"use client"

import { Moon, Sun } from "lucide-react"

export function ThemeToggle() {
  function toggle() {
    const dark = document.documentElement.classList.toggle("dark")
    try {
      localStorage.setItem("aura-theme", dark ? "dark" : "light")
    } catch {
      // The current page still works when the browser disallows storage.
    }
  }

  return (
    <button type="button" onClick={toggle}
      className="inline-flex size-10 shrink-0 items-center justify-center rounded-full text-aura-slate transition-colors hover:bg-muted hover:text-foreground">
      <Moon aria-hidden className="size-[18px] dark:hidden" />
      <Sun aria-hidden className="hidden size-5 text-amber-300 dark:block" />
      <span className="sr-only dark:hidden">Switch to dark mode</span>
      <span className="sr-only hidden dark:block">Switch to light mode</span>
    </button>
  )
}
