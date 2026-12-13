"use client"

import { Info, Lightbulb, Sparkles, Target } from "lucide-react"
import { cn } from "@/lib/utils"
import type {
  GoalProgressSummary,
  GoalRecommendation,
  PlanExplanation,
} from "@/lib/chat-types"
import { formatPlanDuration } from "./calendar-plan-presentation"

interface PlanExplanationBlockProps {
  goalId?: string | null
  automationLevel?: number | null
  goalProgress?: GoalProgressSummary | null
  explanation?: PlanExplanation | null
  recommendations?: GoalRecommendation[] | null
}

const SEVERITY_CLASS: Record<string, string> = {
  critical: "border-theme-red/30 bg-theme-red/10 text-theme-red",
  warning: "border-amber-500/30 bg-amber-500/10 text-amber-200",
  info: "border-aura-sky/30 bg-aura-sky/10 text-aura-sky",
}

export function PlanExplanationBlock({
  goalId,
  automationLevel,
  goalProgress,
  explanation,
  recommendations,
}: PlanExplanationBlockProps) {
  const hasExplanation = Boolean(
    explanation &&
      (explanation.summary?.trim() ||
        explanation.matched_constraints?.length > 0 ||
        explanation.unmet_constraints?.length > 0 ||
        explanation.affected_existing_events?.length > 0),
  )
  const hasContent =
    Boolean(goalId) ||
    Boolean(goalProgress) ||
    hasExplanation ||
    Boolean(recommendations && recommendations.length > 0)

  if (!hasContent) return null

  const pct =
    goalProgress && goalProgress.target_minutes > 0
      ? Math.min(100, Math.round((goalProgress.completed_minutes / goalProgress.target_minutes) * 100))
      : 0

  return (
    <div className="mt-3 space-y-2.5">
      {goalProgress ? (
        <div className="rounded-lg border border-theme-gray-light bg-theme-black/40 p-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-neutral-200">
              <Target className="size-3.5 text-theme-yellow" />
              Goal Progress ({goalProgress.status})
              {typeof automationLevel === "number" ? (
                <span className="rounded bg-theme-gray-light px-1.5 py-0.5 text-[10px] text-neutral-300">
                  Automation L{automationLevel}
                </span>
              ) : null}
            </span>
            <span className="text-[11px] text-neutral-400">
              {formatPlanDuration(goalProgress.completed_minutes)} done ·{" "}
              {formatPlanDuration(goalProgress.scheduled_minutes)} scheduled ·{" "}
              {formatPlanDuration(goalProgress.remaining_minutes)} remaining
            </span>
          </div>
          <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-theme-gray-light">
            <div
              className="h-full rounded-full bg-gradient-to-r from-theme-red to-theme-yellow transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>
      ) : null}

      {hasExplanation && explanation ? (
        <div className="rounded-lg border border-theme-gray-light bg-theme-black/30 p-3 text-xs">
          {explanation.summary?.trim() ? (
            <p className="flex items-start gap-1.5 font-medium text-neutral-200">
              <Sparkles className="mt-0.5 size-3.5 shrink-0 text-theme-yellow" />
              <span>{explanation.summary}</span>
            </p>
          ) : null}
          {explanation.matched_constraints.length > 0 ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {explanation.matched_constraints.map((c) => (
                <span
                  key={c}
                  className="rounded-full border border-green-500/25 bg-green-500/10 px-2 py-0.5 text-[10px] text-green-300"
                >
                  ✓ {c}
                </span>
              ))}
            </div>
          ) : null}
          {explanation.unmet_constraints.length > 0 ? (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {explanation.unmet_constraints.map((c) => (
                <span
                  key={c}
                  className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] text-amber-200"
                >
                  ! {c}
                </span>
              ))}
            </div>
          ) : null}
          {explanation.affected_existing_events.length > 0 ? (
            <p className="mt-2 flex items-center gap-1 text-[11px] text-neutral-400">
              <Info className="size-3 shrink-0" />
              Affected existing events: {explanation.affected_existing_events.join(", ")}
            </p>
          ) : null}
        </div>
      ) : null}

      {recommendations && recommendations.length > 0 ? (
        <div className="space-y-1.5">
          {recommendations.map((rec, idx) => (
            <div
              key={`${rec.finding_type}-${idx}`}
              className={cn(
                "rounded-lg border p-2.5 text-xs",
                SEVERITY_CLASS[rec.severity] ?? SEVERITY_CLASS.info,
              )}
            >
              <p className="flex items-center gap-1.5 font-semibold">
                <Lightbulb className="size-3.5 shrink-0" />
                {rec.title}
              </p>
              <p className="mt-0.5 text-neutral-300">{rec.description}</p>
              {rec.suggested_action ? (
                <p className="mt-1 text-[11px] text-neutral-400">
                  Suggested: {rec.suggested_action}
                </p>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}
