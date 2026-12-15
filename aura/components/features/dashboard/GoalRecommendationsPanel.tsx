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
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#566a8f]">
            <Bell className="size-3.5 text-[#2563eb]" />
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
                    ? "border-red-200 bg-red-50 text-red-700"
                    : isWarning
                      ? "border-amber-200 bg-amber-50 text-amber-800"
                      : isSuccess
                        ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                        : "border-[#dce6f7] bg-white text-[#1e2f4d]",
                )}
              >
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-1.5 font-semibold">
                    {isSuccess ? (
                      <CheckCircle2 className="size-3.5 shrink-0 text-emerald-700" />
                    ) : (
                      <AlertTriangle className={cn("size-3.5 shrink-0", isDanger ? "text-red-600" : "text-[#2563eb]")} />
                    )}
                    {notif.title}
                  </p>
                  <p className="mt-1 text-[#243656]">{notif.body}</p>
                </div>
                <button
                  type="button"
                  aria-label={`Dismiss ${notif.title}`}
                  onClick={() => void onDismissNotification(notif.notification_id)}
                  className="shrink-0 rounded-lg p-1 text-[#566a8f] hover:bg-[#f8fbff] hover:text-[#0b1b3b]"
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
          <h3 className="text-xs font-semibold uppercase tracking-wider text-[#2563eb]">
            Pending Approvals ({pendingApprovals.length})
          </h3>
          {pendingApprovals.map((rev) => {
            const busy = busyGoalId === rev.goal_id
            const items = rev.plan_snapshot?.plan_items ?? []
            return (
              <div
                key={`${rev.goal_id}-rev-${rev.revision}`}
                className="rounded-2xl border border-blue-200 bg-[#f6f9ff] p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-[#0b1b3b]">
                      {rev.plan_snapshot?.objective ?? `Goal Revision #${rev.revision}`}
                    </p>
                    <p className="mt-0.5 text-xs text-[#566a8f]">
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
                      className="inline-flex items-center gap-1 rounded-xl bg-[#2563eb] px-3 py-1.5 text-xs font-bold text-white hover:bg-[#1d4ed8] transition-opacity hover:opacity-90 disabled:opacity-50"
                    >
                      <Check className="size-3.5" /> Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void onGoalAction(rev.goal_id, "reject", { revision: rev.revision })
                      }
                      className="inline-flex items-center gap-1 rounded-xl border border-red-200 px-3 py-1.5 text-xs font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                    >
                      <X className="size-3.5" /> Reject
                    </button>
                  </div>
                </div>

                {rev.reason_summary ? (
                  <p className="mt-2 text-xs text-[#243656]">{rev.reason_summary}</p>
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
                          className="rounded-lg border border-[#dce6f7] bg-[#f8fbff] px-3 py-2 text-xs text-[#243656]"
                        >
                          <span className="font-semibold text-[#0b1b3b]">{item.title}</span>
                          {meta ? ` · ${meta}` : null}
                          {item.reason ? <span className="block text-[11px] text-[#566a8f]">{item.reason}</span> : null}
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
          <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-[#566a8f]">
            <Lightbulb className="size-3.5 text-[#2563eb]" />
            Proactive Recommendations
          </h3>
          {recommendations.map((rec, idx) => (
            <div
              key={`${rec.finding_type}-${idx}`}
              className="rounded-xl border border-[#dce6f7] bg-white p-3.5 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#0b1b3b]">{rec.title}</span>
                <span className="rounded-full border border-blue-200 bg-[#eff6ff] px-2 py-0.5 text-[10px] uppercase text-[#2563eb]">
                  {rec.severity}
                </span>
              </div>
              <p className="mt-1 text-[#243656]">{rec.description}</p>
              {rec.suggested_action ? (
                <p className="mt-1 text-[11px] text-[#566a8f]">
                  Suggested: {rec.suggested_action}
                </p>
              ) : null}
            </div>
          ))}
        </section>
      ) : null}

      <section className="rounded-2xl border border-[#dce6f7] bg-white p-4">
        <button
          type="button"
          onClick={() => setHistoryOpen((v) => !v)}
          aria-expanded={historyOpen}
          className="flex w-full items-center justify-between text-left text-xs font-semibold uppercase tracking-wider text-[#243656]"
        >
          <span className="flex items-center gap-1.5">
            <History className="size-3.5 text-[#2563eb]" />
            Action History &amp; Replanning Log ({actionHistory.length})
          </span>
          {historyOpen ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}
        </button>

        {historyOpen ? (
          actionHistory.length === 0 ? (
            <p className="mt-3 text-xs text-[#566a8f]">No recorded scheduling actions yet.</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {actionHistory.map((item, idx) => (
                <li
                  key={item.id ?? idx}
                  className="rounded-xl border border-[#dce6f7] bg-[#f8fbff] p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[#1e2f4d]">
                      {item.action_type.replace(/_/g, " ")}
                    </span>
                    <span
                      className={cn(
                        "rounded-full border px-2 py-0.5 text-[10px] font-medium uppercase",
                        item.status === "failed" || item.error
                          ? "border-red-200 bg-red-50 text-red-600"
                          : "border-emerald-200 bg-emerald-50 text-emerald-700",
                      )}
                    >
                      {item.status}
                    </span>
                  </div>
                  {item.summary ? <p className="mt-1 text-[#566a8f]">{item.summary}</p> : null}
                  {item.error ? <p className="mt-1 text-red-600">{item.error}</p> : null}
                  {item.created_at ? (
                    <p className="mt-1 text-[10px] text-[#566a8f]">{item.created_at}</p>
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
