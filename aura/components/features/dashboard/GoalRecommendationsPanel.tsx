"use client"

import { useState } from "react"
import {
  AlertTriangle,
  Bell,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  History,
  Lightbulb,
  X,
} from "lucide-react"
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
  actionHistory: GoalActionHistoryItem[]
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
  actionHistory,
  busyGoalId,
  onGoalAction,
  onDismissNotification,
}: GoalRecommendationsPanelProps) {
  const [historyOpen, setHistoryOpen] = useState(false)
  const unreadNotifications = notifications.filter((n) => !n.read_at)

  return (
    <div className="space-y-5">
      {unreadNotifications.length > 0 ? (
        <section aria-label="Warnings and notifications" className="space-y-2">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-400">
            <Bell className="size-3.5 text-theme-yellow" />
            Warnings &amp; Alerts ({unreadNotifications.length})
          </h3>
          {unreadNotifications.map((notif) => {
            const isDanger = notif.severity === "critical" || notif.severity === "error"
            const isWarning = notif.severity === "warning"
            const isSuccess = notif.severity === "success"
            return (
              <div
                key={notif.notification_id}
                className={cn(
                  "flex items-start justify-between gap-3 rounded-xl border p-3.5 text-xs",
                  isDanger
                    ? "border-theme-red/30 bg-theme-red/10 text-red-200"
                    : isWarning
                      ? "border-amber-500/30 bg-amber-500/10 text-amber-100"
                      : isSuccess
                        ? "border-green-500/30 bg-green-500/10 text-green-200"
                        : "border-theme-gray-light bg-theme-gray/60 text-neutral-200",
                )}
              >
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-1.5 font-semibold">
                    {isSuccess ? (
                      <CheckCircle2 className="size-3.5 shrink-0 text-green-400" />
                    ) : (
                      <AlertTriangle className={cn("size-3.5 shrink-0", isDanger ? "text-theme-red" : "text-theme-yellow")} />
                    )}
                    {notif.title}
                  </p>
                  <p className="mt-1 text-neutral-300">{notif.body}</p>
                </div>
                <button
                  type="button"
                  aria-label={`Dismiss ${notif.title}`}
                  onClick={() => void onDismissNotification(notif.notification_id)}
                  className="shrink-0 rounded-lg p-1 text-neutral-400 hover:bg-theme-black/30 hover:text-white"
                >
                  <X className="size-3.5" />
                </button>
              </div>
            )
          })}
        </section>
      ) : null}

      {pendingApprovals.length > 0 ? (
        <section aria-label="Pending approval requests" className="space-y-3">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-theme-yellow">
            Pending Approvals ({pendingApprovals.length})
          </h3>
          {pendingApprovals.map((rev) => {
            const busy = busyGoalId === rev.goal_id
            const items = rev.plan_snapshot?.plan_items ?? []
            return (
              <div
                key={`${rev.goal_id}-rev-${rev.revision}`}
                className="rounded-2xl border border-theme-yellow/30 bg-theme-yellow/5 p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-neutral-100">
                      {rev.plan_snapshot?.objective ?? `Goal Revision #${rev.revision}`}
                    </p>
                    <p className="mt-0.5 text-xs text-neutral-400">
                      Trigger: {rev.trigger_type.replace(/_/g, " ")} · Rev {rev.revision}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void onGoalAction(rev.goal_id, "approve", { revision: rev.revision })
                      }
                      className="inline-flex items-center gap-1 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow px-3 py-1.5 text-xs font-bold text-black transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      <Check className="size-3.5" /> Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void onGoalAction(rev.goal_id, "reject", { revision: rev.revision })
                      }
                      className="inline-flex items-center gap-1 rounded-xl border border-theme-red/30 px-3 py-1.5 text-xs font-medium text-theme-red hover:bg-theme-red/10 disabled:opacity-50"
                    >
                      <X className="size-3.5" /> Reject
                    </button>
                  </div>
                </div>

                {rev.reason_summary ? (
                  <p className="mt-2 text-xs text-neutral-300">{rev.reason_summary}</p>
                ) : null}

                {items.length > 0 ? (
                  <ul className="mt-2.5 space-y-1.5">
                    {items.map((item) => {
                      const timeRange =
                        item.start_time && item.end_time
                          ? `${item.start_time}–${item.end_time}`
                          : null
                      const meta = [
                        item.action_type?.replace(/_/g, " "),
                        item.date,
                        timeRange,
                      ]
                        .filter(Boolean)
                        .join(" · ")
                      return (
                        <li
                          key={item.action_id}
                          className="rounded-lg border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs text-neutral-300"
                        >
                          <span className="font-semibold text-neutral-100">{item.title}</span>
                          {meta ? ` · ${meta}` : null}
                          {item.reason ? <span className="block text-[11px] text-neutral-400">{item.reason}</span> : null}
                        </li>
                      )
                    })}
                  </ul>
                ) : null}

                <PlanExplanationBlock explanation={rev.decision_metadata ?? null} />
              </div>
            )
          })}
        </section>
      ) : null}

      {recommendations.length > 0 ? (
        <section aria-label="Schedule optimization recommendations" className="space-y-2.5">
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-neutral-400">
            <Lightbulb className="size-3.5 text-theme-yellow" />
            Proactive Recommendations
          </h3>
          {recommendations.map((rec, idx) => (
            <div
              key={`${rec.finding_type}-${idx}`}
              className="rounded-xl border border-theme-gray-light bg-theme-gray/60 p-3.5 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-neutral-100">{rec.title}</span>
                <span className="rounded-full border border-theme-yellow/25 bg-theme-yellow/10 px-2 py-0.5 text-[10px] uppercase text-theme-yellow">
                  {rec.severity}
                </span>
              </div>
              <p className="mt-1 text-neutral-300">{rec.description}</p>
              {rec.suggested_action ? (
                <p className="mt-1 text-[11px] text-neutral-400">
                  Suggested: {rec.suggested_action}
                </p>
              ) : null}
            </div>
          ))}
        </section>
      ) : null}

      <section className="rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-4">
        <button
          type="button"
          onClick={() => setHistoryOpen((v) => !v)}
          aria-expanded={historyOpen}
          className="flex w-full items-center justify-between text-left text-xs font-semibold uppercase tracking-wider text-neutral-300"
        >
          <span className="flex items-center gap-1.5">
            <History className="size-3.5 text-theme-yellow" />
            Action History &amp; Replanning Log ({actionHistory.length})
          </span>
          {historyOpen ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
        </button>

        {historyOpen ? (
          actionHistory.length === 0 ? (
            <p className="mt-3 text-xs text-neutral-500">No recorded scheduling actions yet.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {actionHistory.map((item, idx) => (
                <li
                  key={item.id ?? idx}
                  className="rounded-xl border border-theme-gray-light bg-theme-black/30 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-neutral-200">
                      {item.action_type.replace(/_/g, " ")}
                    </span>
                    <span
                      className={cn(
                        "rounded-full border px-2 py-0.5 text-[10px] font-medium uppercase",
                        item.status === "failed" || item.error
                          ? "border-theme-red/30 bg-theme-red/10 text-theme-red"
                          : "border-green-500/25 bg-green-500/10 text-green-400",
                      )}
                    >
                      {item.status}
                    </span>
                  </div>
                  {item.summary ? <p className="mt-1 text-neutral-400">{item.summary}</p> : null}
                  {item.error ? <p className="mt-1 text-theme-red">{item.error}</p> : null}
                  {item.created_at ? (
                    <p className="mt-1 text-[10px] text-neutral-500">{item.created_at}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          )
        ) : null}
      </section>
    </div>
  )
}
