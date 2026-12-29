"use client"

import { Moon, Sun } from "lucide-react"
import { toggleTheme } from "@/lib/theme"

export function ThemeToggle() {
  return (
    <button type="button" onClick={toggleTheme}
      className="inline-flex size-10 shrink-0 items-center justify-center rounded-full text-aura-slate transition-colors hover:bg-muted hover:text-foreground">
      <Moon aria-hidden className="size-[18px] dark:hidden" />
      <Sun aria-hidden className="hidden size-5 text-amber-300 dark:block" />
      <span className="sr-only dark:hidden">Switch to dark mode</span>
      <span className="sr-only hidden dark:block">Switch to light mode</span>
    </button>
  )
}
