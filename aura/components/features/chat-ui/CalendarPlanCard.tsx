"use client"

import { useState } from "react"
import {
  AlertTriangle, CalendarCheck, CalendarClock, CalendarX2, Check,
  CheckCircle2, HelpCircle, Loader2, Pencil, RefreshCw, X, XCircle,
} from "lucide-react"
import { cn } from "@/lib/utils"
import type { CalendarActionData, CalendarPlanDecision, CalendarPlanPhase } from "@/lib/chat-types"
import {
  PHASE_META, formatPlanDuration, resolvePlanPhase,
} from "./calendar-plan-presentation"
import { PlanExplanationBlock } from "./PlanExplanationBlock"
import { PlanBookingMeta, PlanItemRow } from "./PlanItemRow"

interface CalendarPlanCardProps {
  action: CalendarActionData
  onDecision?: (decision: CalendarPlanDecision) => void
}

function PlanPhaseIcon({ phase, className }: { phase: CalendarPlanPhase; className: string }) {
  if (phase === "completed") return <CheckCircle2 className={className} />
  if (phase === "failed") return <XCircle className={className} />
  if (phase === "cancelled") return <CalendarX2 className={className} />
  if (phase === "waiting_for_clarification") return <HelpCircle className={className} />
  if (phase === "partially_completed" || phase === "partial_failure") return <AlertTriangle className={className} />
  if (phase === "executing" || phase === "verifying") return <Loader2 className={className} />
  return <CalendarCheck className={className} />
}

export function CalendarPlanCard({ action, onDecision }: CalendarPlanCardProps) {
  const phase = resolvePlanPhase(action)
  const meta = PHASE_META[phase]
  const revisionKey = `${action.task_id ?? ""}:${action.plan_revision ?? ""}`
  const [submittedKey, setSubmittedKey] = useState<string | null>(null)
  const [modifyOpen, setModifyOpen] = useState(false)
  const [modifyNote, setModifyNote] = useState("")

  const items = action.plan_items ?? []
  const alternatives = action.alternatives ?? []
  const warnings = action.warnings ?? []
  const affectedCount = action.affected_count ?? items.length
  const hasBinding = Boolean(action.task_id) && typeof action.plan_revision === "number"
  const isSubmitting = submittedKey !== null && submittedKey === revisionKey
  const isInteractive =
    phase === "plan_ready" ||
    phase === "waiting_for_confirmation" ||
    phase === "approval_required" ||
    phase === "waiting_for_clarification"
  const canConfirm =
    (phase === "plan_ready" || phase === "waiting_for_confirmation" || phase === "approval_required") &&
    hasBinding &&
    Boolean(onDecision)
  const canAct = isInteractive && hasBinding && Boolean(onDecision)

  const submit = (
    decision: CalendarPlanDecision["decision"],
    extra?: { note?: string; slotIndex?: number },
  ) => {
    if (!onDecision || !action.task_id || typeof action.plan_revision !== "number") return
    if (isSubmitting) return
    setSubmittedKey(revisionKey)
    setModifyOpen(false)
    onDecision({
      taskId: action.task_id,
      planRevision: action.plan_revision,
      ...(action.plan_hash ? { planHash: action.plan_hash } : {}),
      decision,
      ...(action.goal_id ? { goalId: action.goal_id } : {}),
      ...(typeof action.goal_revision === "number" ? { goalRevision: action.goal_revision } : {}),
      ...extra,
    })
  }

  return (
    <div className={cn("mt-3 rounded-2xl border p-4 shadow-2xs animate-in fade-in slide-in-from-bottom-1 duration-300", meta.borderClass)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <PlanPhaseIcon phase={phase} className={cn("size-4 shrink-0", meta.iconClass)} />
          <span className={cn("inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold", meta.badgeClass)}>
            {meta.label}
          </span>
          {typeof action.plan_revision === "number" ? (
            <span className="font-mono text-[11px] text-quiet">Rev {action.plan_revision}</span>
          ) : null}
        </div>
        {affectedCount > 0 ? (
          <span className="text-xs font-medium text-aura-slate">
            {affectedCount} {affectedCount === 1 ? "event" : "events"} affected
          </span>
        ) : null}
      </div>

      {(action.objective || action.message) ? (
        <p className="mt-2 text-sm font-semibold text-foreground">{action.objective ?? action.message}</p>
      ) : null}

      <PlanBookingMeta
        facultyName={action.faculty_name}
        location={action.location}
        meetingLink={action.meeting_link}
        availabilitySummary={action.availability_summary}
      />

      {action.clarification ? (
        <div className="mt-3 rounded-xl border border-sky-200 bg-card p-3">
          <p className="text-xs font-medium text-foreground">{action.clarification.prompt}</p>
          {action.clarification.missing_fields.length > 0 ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {action.clarification.missing_fields.map((field) => (
                <span key={field} className="rounded-md border border-sky-200 bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700">
                  {field}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {items.length > 0 ? (
        <ul className="mt-3 space-y-2">
          {items.map((item) => <PlanItemRow key={item.action_id} item={item} />)}
        </ul>
      ) : null}

      <PlanExplanationBlock
        goalId={action.goal_id}
        automationLevel={action.automation_level}
        goalProgress={action.goal_progress}
        explanation={action.explanation}
        recommendations={action.recommendations}
      />

      {warnings.length > 0 ? (
        <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-800">
          {warnings.map((w, idx) => (
            <p key={idx} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-amber-600" />
              <span>{w}</span>
            </p>
          ))}
        </div>
      ) : null}

      {action.verification_summary ? (
        <div className="mt-3 rounded-xl border border-border bg-card p-2.5 text-xs text-aura-navy-soft">
          <p className="flex items-center gap-1.5 font-semibold text-foreground">
            <Check className="size-3.5 text-emerald-600" />
            Verified {action.verification_summary.verified_count} of {action.verification_summary.total_count} actions
            {action.verification_summary.complete ? "" : " (incomplete)"}
          </p>
          {action.verification_summary.notes.map((note, idx) => (
            <p key={idx} className="mt-1 text-aura-slate">{note}</p>
          ))}
        </div>
      ) : null}

      {alternatives.length > 0 ? (
        <div className="mt-3">
          <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-aura-slate">Alternative slots</p>
          <div className="flex flex-wrap gap-2">
            {alternatives.map((alt) => (
              <button
                key={alt.slot_index}
                type="button"
                disabled={!canAct || isSubmitting}
                onClick={() => submit("alternatives", { slotIndex: alt.slot_index })}
                className="rounded-xl border border-border bg-card px-3 py-2 text-left text-xs text-foreground transition-colors hover:border-aura-cobalt hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span className="font-semibold">
                  {alt.label ? `${alt.label} · ` : ""}{alt.date} · {alt.start_time}–{alt.end_time} ({formatPlanDuration(alt.duration_minutes)})
                </span>
                {typeof alt.available_count === "number" && typeof alt.total_count === "number" ? (
                  <span className="block text-[10px] font-medium text-aura-cobalt-hover">
                    {alt.available_count}/{alt.total_count} free{alt.required_available === false ? " (optional conflict)" : ""}
                  </span>
                ) : null}
                {alt.reason ? <span className="block text-[10px] text-aura-slate">{alt.reason}</span> : null}
                {alt.rank_reasons && alt.rank_reasons.length > 0 ? (
                  <span className="block text-[10px] text-aura-slate">{alt.rank_reasons.join(" · ")}</span>
                ) : null}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {modifyOpen && canAct ? (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            const note = modifyNote.trim()
            if (!note) return
            submit("modify", { note })
          }}
          className="mt-3 flex flex-wrap items-center gap-2"
        >
          <input
            type="text"
            value={modifyNote}
            onChange={(e) => setModifyNote(e.target.value)}
            placeholder="Describe changes (e.g., move second session to Friday)…"
            aria-label="Describe plan changes"
            className="min-w-0 flex-1 rounded-xl border border-input bg-card px-3 py-1.5 text-xs text-foreground placeholder:text-quiet focus:border-aura-cobalt focus:outline-none"
          />
          <button
            type="submit"
            disabled={!modifyNote.trim() || isSubmitting}
            className="rounded-xl bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground hover:bg-action-hover disabled:opacity-50"
          >
            Apply changes
          </button>
        </form>
      ) : null}

      {isInteractive ? (
        canAct ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {canConfirm ? (
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => submit("confirm")}
                className="inline-flex items-center gap-1.5 rounded-xl bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover disabled:opacity-60"
              >
                {isSubmitting ? <Loader2 className="size-3.5 animate-spin" /> : <CalendarCheck className="size-3.5" />}
                Confirm
              </button>
            ) : null}
            {phase === "approval_required" && canAct ? (
              <>
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => submit("approve")}
                  className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-700 hover:bg-emerald-100 disabled:opacity-50"
                >
                  <Check className="size-3.5" />
                  Approve
                </button>
                <button
                  type="button"
                  disabled={isSubmitting}
                  onClick={() => submit("reject")}
                  className="inline-flex items-center gap-1 rounded-xl border border-red-200 bg-card px-3 py-2 text-xs font-semibold text-destructive hover:bg-red-50 disabled:opacity-50"
                >
                  <X className="size-3.5" />
                  Reject
                </button>
              </>
            ) : null}
            <button
              type="button"
              disabled={isSubmitting}
              onClick={() => setModifyOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-aura-navy-soft hover:bg-muted disabled:opacity-50"
            >
              <Pencil className="size-3.5" />
              {phase === "waiting_for_clarification" ? "Reply" : "Modify"}
            </button>
            {phase !== "waiting_for_clarification" ? (
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => submit("alternatives")}
                className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-2 text-xs font-medium text-aura-navy-soft hover:bg-muted disabled:opacity-50"
              >
                <RefreshCw className="size-3.5" />
                Alternatives
              </button>
            ) : null}
            <button
              type="button"
              disabled={isSubmitting}
              onClick={() => submit("cancel")}
              className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 bg-card px-3 py-2 text-xs font-medium text-destructive hover:bg-red-50 disabled:opacity-50"
            >
              <CalendarClock className="size-3.5" />
              Cancel
            </button>
          </div>
        ) : (
          <p className="mt-3 text-xs text-quiet">
            {isSubmitting ? "Submitting your choice…" : "This plan revision is no longer active."}
          </p>
        )
      ) : null}
    </div>
  )
}
