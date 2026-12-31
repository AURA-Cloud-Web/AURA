"use client"

import { Button } from "@/components/ui/button"
import { OptionCard } from "@/components/ui/option-card"
import type { AutomationLevel, AutomationPolicy } from "@/lib/chat-types"
import { AUTOMATION_NAMES } from "@/lib/labels"

const LEVELS: { level: AutomationLevel; detail: string }[] = [
  { level: 0, detail: "It watches your goals and suggests study times. Your calendar is never touched." },
  { level: 1, detail: "It prepares a plan, and nothing is saved until you approve it." },
  { level: 2, detail: "It makes safe changes that can be undone, inside the goals you approved, and tells you." },
  { level: 3, detail: "It manages your goals by itself and keeps a record. You can turn it off at once." },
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
  const visible = LEVELS.filter(({ level }) => level < 3 || policy.advanced_automation_allowed)

  return (
    <section id="automation" className="rounded-2xl border border-border bg-card p-4 sm:p-5">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-foreground">How much AURA may do</h2>
          <p className="mt-0.5 text-sm text-aura-slate">
            {policy.automation_disabled ? "Automation is off." : "You can change this at any time."}
          </p>
        </div>
        {policy.automation_disabled && policy.automation_level === 0 ? null : (
          <Button id="disable-automation-btn" variant="destructive" size="sm" className="max-sm:-ml-3" disabled={saving} onClick={onDisableAll}>
            Turn off automation
          </Button>
        )}
      </div>

      <div role="radiogroup" aria-label="Automation level" className="space-y-2">
        {visible.map(({ level, detail }) => (
          <OptionCard name="AutomationPolicySelector"
            key={level}
            checked={policy.automation_level === level && !policy.automation_disabled}
            disabled={saving}
            onSelect={() => onSelectLevel(level)}
            title={AUTOMATION_NAMES[level]}
          >
            {detail}
          </OptionCard>
        ))}
      </div>
    </section>
  )
}
