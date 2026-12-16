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
  critical: "border-red-200 bg-red-50 text-destructive",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  info: "border-sky-200 bg-sky-50 text-sky-800",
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
        <div className="rounded-xl border border-border bg-card p-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
              <Target className="size-3.5 text-aura-cobalt" />
              Goal Progress ({goalProgress.status})
              {typeof automationLevel === "number" ? (
                <span className="rounded-md bg-accent px-1.5 py-0.5 text-[10px] font-semibold text-aura-cobalt-hover">
                  Automation L{automationLevel}
                </span>
              ) : null}
            </span>
            <span className="text-[11px] text-aura-slate">
              {formatPlanDuration(goalProgress.completed_minutes)} done ·{" "}
              {formatPlanDuration(goalProgress.scheduled_minutes)} scheduled ·{" "}
              {formatPlanDuration(goalProgress.remaining_minutes)} remaining
            </span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-subtle-line">
            <div
              className="h-full rounded-full bg-primary transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>
      ) : null}

      {hasExplanation && explanation ? (
        <div className="rounded-xl border border-border bg-card p-3 text-xs">
          {explanation.summary?.trim() ? (
            <p className="flex items-start gap-1.5 font-medium text-foreground">
              <Sparkles className="mt-0.5 size-3.5 shrink-0 text-aura-cobalt" />
              <span>{explanation.summary}</span>
            </p>
          ) : null}
          {explanation.matched_constraints.length > 0 ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {explanation.matched_constraints.map((c) => (
                <span
                  key={c}
                  className="rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-medium text-emerald-700"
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
                  className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-medium text-amber-800"
                >
                  ! {c}
                </span>
              ))}
            </div>
          ) : null}
          {explanation.affected_existing_events.length > 0 ? (
            <p className="mt-2 flex items-center gap-1 text-[11px] text-aura-slate">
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
                "rounded-xl border p-2.5 text-xs",
                SEVERITY_CLASS[rec.severity] ?? SEVERITY_CLASS.info,
              )}
            >
              <p className="flex items-center gap-1.5 font-semibold">
                <Lightbulb className="size-3.5 shrink-0" />
                {rec.title}
              </p>
              <p className="mt-0.5 text-aura-navy-soft">{rec.description}</p>
              {rec.suggested_action ? (
                <p className="mt-1 text-[11px] text-aura-slate">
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
