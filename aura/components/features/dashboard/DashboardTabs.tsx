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
    <div role="tablist" aria-label={label} className="grid grid-flow-col auto-cols-fr gap-1.5 md:flex md:flex-wrap">
      {tabs.map(({ id, label, shortLabel, icon: Icon, badge }, index) => {
        const selected = active === id
        return (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={selected}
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
              "relative flex min-h-11 flex-col items-center justify-center gap-1 rounded-xl border px-1 py-1.5 text-[11px] font-semibold leading-tight transition-colors md:min-h-9 md:flex-row md:gap-2 md:px-3.5 md:py-2 md:text-xs",
              selected
                ? "border-transparent bg-primary text-primary-foreground shadow-xs"
                : "border-border bg-aura-surface-subtle text-aura-slate hover:border-hover-line hover:bg-card hover:text-aura-navy",
            )}
          >
            <Icon className="size-4 md:size-3.5" />
            <span className="md:hidden">{shortLabel}</span>
            <span className="hidden md:inline">{label}</span>
            {!!badge && (
              <span className="absolute right-0.5 top-0.5 rounded-full bg-accent px-1.5 py-0.5 text-[10px] font-bold text-accent-foreground md:static">
                {badge}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
