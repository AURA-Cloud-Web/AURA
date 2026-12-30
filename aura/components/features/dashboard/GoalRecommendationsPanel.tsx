"use client"

import { useState } from "react"
import { AlertTriangle, Bell, CheckCircle2, ChevronDown, X } from "lucide-react"
import { StatusPill } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { formatMoment } from "@/lib/format"
import { humanize, shortDay } from "@/lib/labels"
import { cn } from "@/lib/utils"
import type {
  GoalActionHistoryItem,
  GoalNotification,
  GoalRecommendation,
  GoalRevision,
} from "@/lib/chat-types"
import type { GoalActionType } from "@/hooks/use-scheduling-goals"
import { PlanExplanationBlock } from "@/components/features/chat-ui/PlanExplanationBlock"

interface GoalRecommendationsPanelProps {
  pendingApprovals: GoalRevision[]
  recommendations: GoalRecommendation[]
  notifications: GoalNotification[]
  busyGoalId: string | null
  onGoalAction: (
    goalId: string,
    action: GoalActionType,
    opts?: { revision?: number; reason?: string },
  ) => Promise<boolean>
  onDismissNotification: (notificationId: string) => Promise<void>
}

export function GoalRecommendationsPanel({
  pendingApprovals,
  recommendations,
  notifications,
  busyGoalId,
  onGoalAction,
  onDismissNotification,
}: GoalRecommendationsPanelProps) {
  const unreadNotifications = notifications.filter((n) => !n.read_at)

  if (!unreadNotifications.length && !pendingApprovals.length && !recommendations.length) return null

  return (
    <div className="space-y-6">
      {pendingApprovals.length > 0 ? (
        <section aria-label="Pending approval requests" className="space-y-3">
          <h3 className="text-base font-semibold tracking-tight text-foreground">
            Waiting for your OK ({pendingApprovals.length})
          </h3>
          {pendingApprovals.map((rev) => {
            const busy = busyGoalId === rev.goal_id
            const items = rev.plan_snapshot?.plan_items ?? []
            return (
              <div key={`${rev.goal_id}-rev-${rev.revision}`} className="rounded-2xl border border-hover-line bg-card p-4 text-sm sm:p-5">
                <p className="text-base font-semibold tracking-tight text-foreground">
                  {rev.plan_snapshot?.objective ?? "New plan for your goal"}
                </p>
                <p className="mt-0.5 text-aura-slate">
                  {rev.reason_summary ?? `Why: ${humanize(rev.trigger_type).toLowerCase()}.`}
                </p>

                {items.length > 0 ? (
                  <ul className="mt-3 divide-y divide-border border-y border-border">
                    {items.map((item) => (
                      <li key={item.action_id} className="flex flex-wrap items-baseline gap-x-4 py-2">
                        <span className="min-w-0 flex-1 basis-40 font-medium text-foreground">{item.title}</span>
                        <span className="tabular-nums text-aura-slate">
                          {[item.date ? shortDay(item.date) : null, item.start_time && item.end_time ? `${item.start_time} to ${item.end_time}` : null]
                            .filter(Boolean)
                            .join(", ")}
                        </span>
                        {item.reason ? <span className="w-full text-xs text-quiet">{item.reason}</span> : null}
                      </li>
                    ))}
                  </ul>
                ) : null}

                <PlanExplanationBlock explanation={rev.decision_metadata ?? null} />

                <div className="mt-4 flex items-center gap-2">
                  <Button size="sm" disabled={busy} onClick={() => void onGoalAction(rev.goal_id, "approve", { revision: rev.revision })}>
                    Approve
                  </Button>
                  <Button variant="ghost" size="sm" disabled={busy} onClick={() => void onGoalAction(rev.goal_id, "reject", { revision: rev.revision })}>
                    Reject
                  </Button>
                </div>
              </div>
            )
          })}
        </section>
      ) : null}

      {unreadNotifications.length > 0 ? (
        <section aria-label="Warnings and notifications" className="space-y-2">
          {unreadNotifications.map((notif) => {
            const isDanger = notif.severity === "critical" || notif.severity === "error"
            const isSuccess = notif.severity === "success"
            const isWarning = notif.severity === "warning"
            const Icon = isSuccess ? CheckCircle2 : isDanger || isWarning ? AlertTriangle : Bell
            return (
              <div
                key={notif.notification_id}
                className={cn(
                  "flex items-start gap-3 rounded-xl py-2.5 pl-4 pr-2 text-sm",
                  isDanger ? "bg-red-50" : isWarning ? "bg-amber-50" : isSuccess ? "bg-emerald-50" : "bg-muted",
                )}
              >
                <Icon
                  aria-hidden="true"
                  className={cn("mt-1.5 size-4 shrink-0", isDanger ? "text-destructive" : isSuccess ? "text-emerald-700" : isWarning ? "text-amber-800" : "text-aura-slate")}
                />
                <div className="min-w-0 flex-1 py-1">
                  <p className="font-semibold text-foreground">{notif.title}</p>
                  <p className="mt-0.5 text-aura-navy-soft">{notif.body}</p>
                </div>
                <Button variant="ghost" size="icon" aria-label={`Dismiss ${notif.title}`} onClick={() => void onDismissNotification(notif.notification_id)}>
                  <X aria-hidden="true" />
                </Button>
              </div>
            )
          })}
        </section>
      ) : null}

      {recommendations.length > 0 ? (
        <section aria-label="Schedule optimization recommendations" className="rounded-2xl border border-border bg-card p-4 sm:p-5">
          <h3 className="text-base font-semibold tracking-tight text-foreground">Suggestions</h3>
          <ul className="mt-2 divide-y divide-border">
            {recommendations.map((rec, idx) => (
              <li key={`${rec.finding_type}-${idx}`} className="py-2.5 text-sm last:pb-0">
                <p className="font-medium text-foreground">{rec.title}</p>
                <p className="mt-0.5 text-aura-slate">
                  {rec.description} {rec.suggested_action ? <span className="text-aura-navy-soft">{rec.suggested_action}</span> : null}
                </p>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

/** What AURA did to the goals, newest first. */
export function GoalHistory({ items }: { items: GoalActionHistoryItem[] }) {
  const [open, setOpen] = useState(false)
  if (items.length === 0) return null
  return (
    <section>
      <Button variant="ghost" size="sm" onClick={() => setOpen((v) => !v)} aria-expanded={open} className="-ml-3">
        What AURA changed ({items.length})
        <ChevronDown className={cn("transition-transform", open && "rotate-180")} aria-hidden="true" />
      </Button>
      {open ? (
        <ul className="mt-2 divide-y divide-border rounded-2xl border border-border bg-card text-sm">
          {items.map((item, idx) => (
            <li key={item.id ?? idx} className="px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-foreground">{humanize(item.action_type)}</span>
                <StatusPill tone={item.status === "failed" || item.error ? "error" : "success"}>{humanize(item.status)}</StatusPill>
              </div>
              {item.summary ? <p className="mt-0.5 text-aura-slate">{item.summary}</p> : null}
              {item.error ? <p className="mt-0.5 text-destructive">{item.error}</p> : null}
              {item.created_at ? <p className="mt-0.5 text-xs text-quiet">{formatMoment(item.created_at)}</p> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
