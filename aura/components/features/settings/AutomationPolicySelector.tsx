"use client"

import { Bot, ShieldOff } from "lucide-react"
import { cn } from "@/lib/utils"
import type { AutomationLevel, AutomationPolicy } from "@/lib/chat-types"

const AUTOMATION_OPTIONS: Array<{
  level: AutomationLevel
  title: string
  desc: string
}> = [
  {
    level: 0,
    title: "Level 0 — Suggest Only (Default)",
    desc: "Monitor active goals and recommend slots without mutating Google Calendar automatically.",
  },
  {
    level: 1,
    title: "Level 1 — Confirm Every Change",
    desc: "Propose schedules and replans, requiring your explicit approval before every calendar write.",
  },
  {
    level: 2,
    title: "Level 2 — Limited Approved Automation",
    desc: "Automatically execute reversible, low-risk updates only within approved goal bounds and notify you.",
  },
  {
    level: 3,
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
      className="rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-6 shadow-2xl backdrop-blur-xl"
    >
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold text-neutral-100">
            <Bot className="size-4 text-theme-yellow" />
            Automation Policy
          </h2>
          <p className="mt-1 text-xs text-neutral-400">
            Controls how AURA acts on active goals and replanning recommendations.
          </p>
        </div>
        <button
          id="disable-automation-btn"
          type="button"
          disabled={saving || (policy.automation_disabled && policy.automation_level === 0)}
          onClick={onDisableAll}
          className="inline-flex items-center gap-1.5 rounded-xl border border-theme-red/30 bg-theme-red/10 px-3 py-1.5 text-xs font-semibold text-theme-red transition-colors hover:bg-theme-red/20 disabled:opacity-50"
        >
          <ShieldOff className="size-3.5" />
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
                "flex w-full flex-col rounded-xl border p-3.5 text-left transition-colors",
                selected
                  ? "border-theme-yellow/50 bg-theme-yellow/10"
                  : "border-theme-gray-light bg-theme-black/30 hover:border-theme-gray-lighter",
              )}
            >
              <span className="text-xs font-semibold text-neutral-100">{opt.title}</span>
              <span className="mt-1 text-[11px] leading-relaxed text-neutral-400">{opt.desc}</span>
            </button>
          )
        })}
      </div>
    </section>
  )
}
