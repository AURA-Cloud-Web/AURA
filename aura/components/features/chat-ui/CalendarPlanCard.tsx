"use client"

import { useState } from "react"
import { AlertTriangle, Loader2 } from "lucide-react"
import type { CalendarActionData, CalendarPlanDecision } from "@/lib/chat-types"
import {
  PHASE_META, formatPlanDuration, resolvePlanPhase,
} from "./calendar-plan-presentation"
import { PlanExplanationBlock } from "./PlanExplanationBlock"
import { PlanBookingMeta, PlanItemRow } from "./PlanItemRow"
import { StatusPill } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { choiceClass, inputClass } from "@/components/ui/fields"
import { shortDay } from "@/lib/labels"

interface CalendarPlanCardProps {
  action: CalendarActionData
  onDecision?: (decision: CalendarPlanDecision) => void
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
    <div className="mt-3 rounded-2xl border border-border bg-card p-4 animate-in fade-in slide-in-from-bottom-1 duration-300">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <StatusPill tone={meta.tone}>
          {phase === "executing" || phase === "verifying" ? <Loader2 className="size-3 animate-spin" aria-hidden="true" /> : null}
          {meta.label}
        </StatusPill>
        {affectedCount > 0 ? (
          <span className="text-xs text-quiet">{affectedCount} {affectedCount === 1 ? "event" : "events"}</span>
        ) : null}
      </div>

      {(action.objective || action.message) ? (
        <p className="mt-2.5 text-base font-semibold text-foreground">{action.objective ?? action.message}</p>
      ) : null}

      <PlanBookingMeta
        facultyName={action.faculty_name}
        location={action.location}
        meetingLink={action.meeting_link}
        availabilitySummary={action.availability_summary}
      />

      {action.clarification ? (
        <div className="mt-3 rounded-xl bg-accent px-3.5 py-3">
          <p className="text-sm font-medium text-foreground">{action.clarification.prompt}</p>
          {action.clarification.missing_fields.length > 0 ? (
            <p className="mt-1 text-xs text-aura-slate">
              Still needed: {action.clarification.missing_fields.map((name) => name.replace(/_/g, " ")).join(", ")}
            </p>
          ) : null}
        </div>
      ) : null}

      {items.length > 0 ? (
        <ul className="mt-3 divide-y divide-border border-y border-border">
          {items.map((item) => <PlanItemRow key={item.action_id} item={item} />)}
        </ul>
      ) : null}

      <PlanExplanationBlock
        goalId={action.goal_id}
        goalProgress={action.goal_progress}
        explanation={action.explanation}
        recommendations={action.recommendations}
      />

      {warnings.length > 0 ? (
        <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-800">
          {warnings.map((w, idx) => (
            <p key={idx} className="flex items-start gap-1.5">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
              <span>{w}</span>
            </p>
          ))}
        </div>
      ) : null}

      {action.verification_summary ? (
        <div className="mt-3 text-sm text-aura-slate">
          <p className="font-medium text-foreground">
            {action.verification_summary.verified_count} of {action.verification_summary.total_count} changes checked in your calendar
          </p>
          {action.verification_summary.notes.map((note, idx) => (
            <p key={idx} className="mt-1">{note}</p>
          ))}
        </div>
      ) : null}

      {alternatives.length > 0 ? (
        <div className="mt-3">
          <p className="mb-1.5 text-xs font-medium text-aura-navy-soft">Other times</p>
          <div className="flex flex-wrap gap-2">
            {alternatives.map((alt) => (
              <button
                key={alt.slot_index}
                type="button"
                disabled={!canAct || isSubmitting}
                onClick={() => submit("alternatives", { slotIndex: alt.slot_index })}
                className={`${choiceClass(false)} text-left disabled:cursor-not-allowed disabled:opacity-50`}
              >
                <span className="block font-semibold tabular-nums text-foreground">
                  {shortDay(alt.date)}, {alt.start_time}–{alt.end_time}
                </span>
                <span className="block text-xs font-normal text-quiet">
                  {[
                    alt.label,
                    formatPlanDuration(alt.duration_minutes),
                    typeof alt.available_count === "number" && typeof alt.total_count === "number"
                      ? `${alt.available_count} of ${alt.total_count} free${alt.required_available === false ? ", an optional person is busy" : ""}`
                      : null,
                    alt.reason,
                    ...(alt.rank_reasons ?? []),
                  ].filter(Boolean).join(", ")}
                </span>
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
          className="mt-3 flex items-center gap-2"
        >
          <input
            type="text"
            value={modifyNote}
            onChange={(e) => setModifyNote(e.target.value)}
            placeholder="Move the second session to Friday"
            aria-label="Describe plan changes"
            className={`${inputClass} min-w-0 flex-1`}
          />
          <Button type="submit" disabled={!modifyNote.trim() || isSubmitting}>
            Apply changes
          </Button>
        </form>
      ) : null}

      {isInteractive ? (
        canAct ? (
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {/* The server reads "approve" as "confirm" and "reject" as "cancel", so each is one button. */}
            {canConfirm ? (
              <Button disabled={isSubmitting} onClick={() => submit(phase === "approval_required" ? "approve" : "confirm")}>
                {isSubmitting ? <Loader2 className="animate-spin" aria-hidden="true" /> : null}
                {phase === "approval_required" ? "Approve" : "Confirm"}
              </Button>
            ) : null}
            <Button variant="outline" disabled={isSubmitting} onClick={() => setModifyOpen((v) => !v)} aria-expanded={modifyOpen}>
              {phase === "waiting_for_clarification" ? "Reply" : "Change"}
            </Button>
            {phase !== "waiting_for_clarification" ? (
              <Button variant="outline" disabled={isSubmitting} onClick={() => submit("alternatives")}>
                Other times
              </Button>
            ) : null}
            <Button
              variant="destructive"
              disabled={isSubmitting}
              onClick={() => submit(phase === "approval_required" ? "reject" : "cancel")}
            >
              {phase === "approval_required" ? "Reject" : "Cancel"}
            </Button>
          </div>
        ) : (
          <p className="mt-3 text-xs text-quiet">
            {isSubmitting ? "Sending your choice…" : "This plan is no longer active."}
          </p>
        )
      ) : null}
    </div>
  )
}
