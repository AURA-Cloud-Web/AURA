"use client"

import { Check, TriangleAlert } from "lucide-react"
import { cn } from "@/lib/utils"
import type {
  GoalProgressSummary,
  GoalRecommendation,
  PlanExplanation,
} from "@/lib/chat-types"
import { formatPlanDuration } from "./calendar-plan-presentation"

interface PlanExplanationBlockProps {
  goalId?: string | null
  goalProgress?: GoalProgressSummary | null
  explanation?: PlanExplanation | null
  recommendations?: GoalRecommendation[] | null
}

const SEVERITY_CLASS: Record<string, string> = {
  critical: "border-red-200 bg-red-50 text-destructive",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  info: "border-border bg-muted text-foreground",
}

export function PlanExplanationBlock({
  goalId,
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
        <div className="rounded-xl bg-muted px-3.5 py-3">
          <p className="text-sm text-aura-slate">
            <span className="font-semibold text-foreground">
              {formatPlanDuration(goalProgress.completed_minutes)} of {formatPlanDuration(goalProgress.target_minutes)} done
            </span>
            {goalProgress.scheduled_minutes > 0 ? `, ${formatPlanDuration(goalProgress.scheduled_minutes)} planned` : ""}
          </p>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-border">
            <div
              className="h-full rounded-full bg-primary transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>
      ) : null}

      {hasExplanation && explanation ? (
        <div className="space-y-1.5 text-sm text-aura-slate">
          {explanation.summary?.trim() ? <p className="text-foreground">{explanation.summary}</p> : null}
          <ul className="space-y-1">
            {explanation.matched_constraints.map((c) => (
              <li key={c} className="flex items-start gap-1.5">
                <Check className="mt-0.5 size-4 shrink-0 text-emerald-700" aria-label="Fits:" /> <span>{c}</span>
              </li>
            ))}
            {explanation.unmet_constraints.map((c) => (
              <li key={c} className="flex items-start gap-1.5">
                <TriangleAlert className="mt-0.5 size-4 shrink-0 text-amber-700" aria-label="Does not fit:" /> <span>{c}</span>
              </li>
            ))}
          </ul>
          {explanation.affected_existing_events.length > 0 ? (
            <p>Also changes: {explanation.affected_existing_events.join(", ")}</p>
          ) : null}
        </div>
      ) : null}

      {recommendations && recommendations.length > 0 ? (
        <div className="space-y-1.5">
          {recommendations.map((rec, idx) => (
            <div
              key={`${rec.finding_type}-${idx}`}
              className={cn(
                "rounded-xl border px-3.5 py-2.5 text-sm",
                SEVERITY_CLASS[rec.severity] ?? SEVERITY_CLASS.info,
              )}
            >
              <p className="font-semibold">{rec.title}</p>
              <p className="mt-0.5 text-aura-navy-soft">{rec.description}</p>
              {rec.suggested_action ? (
                <p className="mt-1 text-aura-slate">
                  Try this: {rec.suggested_action}
                </p>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  )
}
