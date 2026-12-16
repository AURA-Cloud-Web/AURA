"use client"

import { Bot, ShieldOff } from "lucide-react"
import { cn } from "@/lib/utils"
import type { AutomationLevel, AutomationPolicy } from "@/lib/chat-types"

const AUTOMATION_OPTIONS: Array<{
  level: AutomationLevel
  badge: string
  shortTitle: string
  title: string
  desc: string
}> = [
  {
    level: 0,
    badge: "Level 0",
    shortTitle: "Suggest Only (Default)",
    title: "Level 0 — Suggest Only (Default)",
    desc: "Monitor active goals and recommend study slots without editing Google Calendar automatically.",
  },
  {
    level: 1,
    badge: "Level 1",
    shortTitle: "Confirm Every Change",
    title: "Level 1 — Confirm Every Change",
    desc: "Propose schedules and replans, requiring your explicit approval before every calendar write.",
  },
  {
    level: 2,
    badge: "Level 2",
    shortTitle: "Limited Approved Automation",
    title: "Level 2 — Limited Approved Automation",
    desc: "Auto-apply reversible, low-risk updates within approved goal bounds and notify you.",
  },
  {
    level: 3,
    badge: "Level 3",
    shortTitle: "Advanced Automation (Opt-in)",
    title: "Level 3 — Advanced Automation (Opt-in)",
    desc: "Full goal-scoped automation with strict audit trail and instant disable control.",
  },
]

interface AutomationPolicySelectorProps {
  policy: AutomationPolicy
  saving: boolean
  onSelectLevel: (level: AutomationLevel) => void
  onDisableAll: () => void
}

export function AutomationPolicySelector({
  policy,
  saving,
  onSelectLevel,
  onDisableAll,
}: AutomationPolicySelectorProps) {
  const visibleOptions = AUTOMATION_OPTIONS.filter(
    (opt) => opt.level < 3 || policy.advanced_automation_allowed,
  )

  return (
    <section
      id="automation"
      className="rounded-2xl border border-border bg-card p-4 shadow-[0_1px_3px_rgba(23,37,84,0.04)] sm:p-5"
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-subtle-line pb-3.5">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-xl bg-accent text-aura-cobalt ring-1 ring-blue-100">
            <Bot className="size-4" />
          </span>
          <div>
            <h2 className="text-sm font-bold text-aura-navy">Automation Policy</h2>
            <p className="text-[11px] text-quiet">
              Choose how much control AURA has over your calendar.
            </p>
          </div>
        </div>
        <button
          id="disable-automation-btn"
          type="button"
          disabled={saving || (policy.automation_disabled && policy.automation_level === 0)}
          onClick={onDisableAll}
          className="inline-flex items-center gap-1 rounded-xl border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] font-semibold text-destructive transition-colors hover:bg-red-100 disabled:opacity-50"
        >
          <ShieldOff className="size-3" />
          {policy.automation_disabled ? "Automation Disabled" : "Disable Automation"}
        </button>
      </div>

      <div role="radiogroup" aria-label="Automation level" className="space-y-2.5">
        {visibleOptions.map((opt) => {
          const selected = policy.automation_level === opt.level && !policy.automation_disabled
          return (
            <button
              key={opt.level}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={saving}
              onClick={() => onSelectLevel(opt.level)}
              className={cn(
                "flex w-full items-start gap-3 rounded-xl border p-3 text-left transition-all",
                selected
                  ? "border-aura-cobalt bg-accent/70 ring-1 ring-aura-cobalt/20"
                  : "border-border bg-aura-surface-subtle hover:border-hover-line hover:bg-card",
              )}
            >
              <span
                className={cn(
                  "mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border transition-colors",
                  selected ? "border-aura-cobalt bg-primary" : "border-input bg-card",
                )}
                aria-hidden="true"
              >
                {selected ? <span className="size-1.5 rounded-full bg-card" /> : null}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={cn(
                      "rounded-md px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide",
                      selected
                        ? "bg-primary text-primary-foreground"
                        : "bg-border/80 text-aura-slate",
                    )}
                  >
                    {opt.badge}
                  </span>
                  <span className="text-xs font-semibold text-aura-navy">{opt.shortTitle}</span>
                </span>
                <span className="mt-1 block text-[11px] leading-relaxed text-quiet">
                  {opt.desc}
                </span>
              </span>
            </button>
          )
        })}
      </div>
    </section>
  )
}
