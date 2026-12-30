"use client"

import type { LucideIcon } from "lucide-react"
import { cn } from "@/lib/utils"

interface DashboardTabsProps<T extends string> {
  label: string
  tabs: readonly {
    id: T
    label: string
    shortLabel: string
    icon: LucideIcon
    badge?: number
  }[]
  active: T
  onSelect: (id: T) => void
}

export function DashboardTabs<T extends string>({ label, tabs, active, onSelect }: DashboardTabsProps<T>) {
  return (
    // The row slides when the tabs do not fit, and touches the header's bottom line.
    <div
      role="tablist"
      aria-label={label}
      className="-mx-4 -mb-px flex overflow-x-auto px-4 [scrollbar-width:none] md:mx-0 md:gap-6 md:px-0"
    >
      {tabs.map(({ id, label, shortLabel, icon: Icon, badge }, index) => {
        const selected = active === id
        return (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={selected}
            aria-label={badge ? `${label}, ${badge} waiting` : label}
            tabIndex={selected ? 0 : -1}
            onClick={() => onSelect(id)}
            onKeyDown={event => {
              const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1 }
              if (!Object.hasOwn(next, event.key)) return
              event.preventDefault()
              const target = (next[event.key as keyof typeof next] + tabs.length) % tabs.length
              event.currentTarget.parentElement?.querySelectorAll("button")[target].focus()
              onSelect(tabs[target].id)
            }}
            className={cn(
              "flex min-h-11 flex-auto shrink-0 items-center justify-center gap-2 border-b-2 px-2 text-sm font-medium transition-colors focus-visible:-outline-offset-2 md:flex-none md:px-0.5",
              selected
                ? "border-primary text-foreground"
                : "border-transparent text-aura-slate hover:border-input hover:text-foreground",
            )}
          >
            <Icon aria-hidden="true" className={cn("hidden size-4 md:block", selected ? "text-aura-cobalt" : "text-quiet")} />
            <span className="md:hidden">{shortLabel}</span>
            <span className="hidden md:inline">{label}</span>
            {badge ? (
              <span className="min-w-5 rounded-full bg-primary px-1.5 text-center text-2xs font-semibold tabular-nums text-primary-foreground">
                {badge}
              </span>
            ) : null}
          </button>
        )
      })}
    </div>
  )
}
