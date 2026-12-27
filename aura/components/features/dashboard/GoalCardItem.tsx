"use client"

import { useState } from "react"
import { Calendar, Clock, Pause, Pencil, Play, RefreshCw, XCircle } from "lucide-react"
import { FieldError } from "@/components/ui/field-error"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { cn } from "@/lib/utils"
import type { GoalStatus, SchedulingGoal } from "@/lib/chat-types"
import type { CreateGoalInput, GoalActionType } from "@/hooks/use-scheduling-goals"
import { formatPlanDuration } from "@/components/features/chat-ui/calendar-plan-presentation"

const STATUS_BADGE: Record<GoalStatus, string> = {
  ACTIVE: "border-emerald-200 bg-emerald-50 text-emerald-700",
  PAUSED: "border-amber-200 bg-amber-50 text-amber-800",
  COMPLETED: "border-blue-200 bg-accent text-aura-cobalt",
  EXPIRED: "border-neutral-600/40 bg-border/30 text-aura-slate",
  CANCELLED: "border-red-200 bg-red-50 text-destructive",
  BLOCKED: "border-red-300 bg-red-50 text-destructive",
}

interface GoalCardItemProps {
  goal: SchedulingGoal
  busy: boolean
  onAction: (goalId: string, action: GoalActionType) => Promise<boolean>
  onUpdate: (goalId: string, patch: Partial<CreateGoalInput>) => Promise<boolean>
}

export function GoalCardItem({ goal, busy, onAction, onUpdate }: GoalCardItemProps) {
  const [editing, setEditing] = useState(false)
  const [targetHours, setTargetHours] = useState(String(Math.max(1, Math.round(goal.target_minutes / 60))))
  const [deadline, setDeadline] = useState(goal.deadline_at ? goal.deadline_at.slice(0, 10) : "")
  const [priority, setPriority] = useState(String(goal.priority ?? 3))

  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"hours" | "priority">()

  const remaining =
    goal.remaining_minutes ?? Math.max(0, goal.target_minutes - goal.completed_minutes)
  const pct =
    goal.target_minutes > 0
      ? Math.min(100, Math.round((goal.completed_minutes / goal.target_minutes) * 100))
      : 0

  const isMutable = goal.status === "ACTIVE" || goal.status === "PAUSED" || goal.status === "BLOCKED"

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault()
    const hours = Number(targetHours)
    const level = Number(priority)
    if (!show({
      hours: !(hours > 0 && hours <= 200) ? "Target hours must be between 1 and 200." : undefined,
      priority: !(level >= 1 && level <= 5) ? "Priority must be between 1 and 5." : undefined,
    })) return
    const ok = await onUpdate(goal.goal_id, {
      target_minutes: Math.round(hours * 60),
      deadline_at: deadline ? new Date(`${deadline}T23:59:00`).toISOString() : undefined,
      priority: level,
    })
    if (ok) setEditing(false)
  }

  return (
    <article className="rounded-2xl border border-border bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-sm font-semibold text-foreground">{goal.title}</h4>
            <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-semibold", STATUS_BADGE[goal.status])}>
              {goal.status}
            </span>
            <span className="rounded-full border border-border bg-aura-surface-subtle px-2 py-0.5 text-[10px] text-aura-navy-soft">
              Auto L{goal.automation_level}
            </span>
          </div>
          {goal.description ? (
            <p className="mt-1 text-xs text-aura-slate">{goal.description}</p>
          ) : null}
        </div>
        <span className="text-xs font-mono text-aura-slate">Priority {goal.priority}</span>
      </div>

      <div className="mt-3">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-xs text-aura-navy-soft">
          <span>
            {formatPlanDuration(goal.completed_minutes)} / {formatPlanDuration(goal.target_minutes)} completed ({pct}%)
          </span>
          <span className="text-aura-slate">
            {formatPlanDuration(remaining)} remaining · {formatPlanDuration(goal.scheduled_minutes)} scheduled
          </span>
        </div>
        <div className="h-2 w-full overflow-hidden rounded-full bg-aura-surface-subtle">
          <div
            className="h-full rounded-full bg-primary text-primary-foreground hover:bg-action-hover transition-all"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-3 text-[11px] text-aura-slate">
        {goal.deadline_at ? (
          <span className="inline-flex items-center gap-1">
            <Calendar className="size-3 text-aura-cobalt" />
            Deadline: {goal.deadline_at.slice(0, 10)}
          </span>
        ) : null}
        {goal.last_evaluated_at ? (
          <span className="inline-flex items-center gap-1">
            <Clock className="size-3" />
            Evaluated: {goal.last_evaluated_at.slice(0, 16).replace("T", " ")}
          </span>
        ) : null}
      </div>

      {goal.event_refs && goal.event_refs.length > 0 ? (
        <div className="mt-3 rounded-xl border border-border bg-aura-surface-subtle p-2.5">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-aura-slate">
            Scheduled Sessions ({goal.event_refs.length})
          </p>
          <ul className="space-y-1 text-xs text-aura-navy-soft">
            {goal.event_refs.slice(0, 4).map((ev, idx) => (
              <li key={ev.event_id ?? idx}>
                {ev.title ?? "Study session"}
                {ev.date ? ` · ${ev.date}` : ""}
                {ev.start_time && ev.end_time ? ` ${ev.start_time}–${ev.end_time}` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {editing ? (
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleSaveEdit(e)} className="mt-3 grid grid-cols-1 gap-2 rounded-xl border border-border bg-aura-surface-subtle p-3 sm:grid-cols-3">
          <div className="text-xs">
            <label>
              <span className="mb-1 block text-aura-slate">Target hours</span>
              <input {...field("hours")} type="number" min={1} max={200} value={targetHours} onChange={(e) => setTargetHours(e.target.value)} className="w-full rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-xs text-foreground" />
            </label>
            <FieldError {...fieldError("hours")} />
          </div>
          <label className="text-xs">
            <span className="mb-1 block text-aura-slate">Deadline</span>
            <input type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} className="w-full rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-xs text-foreground" />
          </label>
          <div className="text-xs">
            <label>
              <span className="mb-1 block text-aura-slate">Priority (1-5)</span>
              <input {...field("priority")} type="number" min={1} max={5} value={priority} onChange={(e) => setPriority(e.target.value)} className="w-full rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-xs text-foreground" />
            </label>
            <FieldError {...fieldError("priority")} />
          </div>
          <div className="flex gap-2 sm:col-span-3">
            <button type="submit" disabled={busy} className="rounded-lg bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground hover:bg-action-hover disabled:opacity-50">
              Save
            </button>
            <button type="button" onClick={() => setEditing(false)} className="rounded-lg border border-border px-3 py-1.5 text-xs text-aura-navy-soft">
              Close
            </button>
          </div>
        </form>
      ) : null}

      {isMutable ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {goal.status === "ACTIVE" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void onAction(goal.goal_id, "pause")}
              className="inline-flex items-center gap-1 rounded-xl border border-border px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-50"
            >
              <Pause className="size-3" /> Pause
            </button>
          ) : null}
          {goal.status === "PAUSED" ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void onAction(goal.goal_id, "resume")}
              className="inline-flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
            >
              <Play className="size-3" /> Resume
            </button>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={() => void onAction(goal.goal_id, "replan")}
            className="inline-flex items-center gap-1 rounded-xl border border-border px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-50"
          >
            <RefreshCw className="size-3" /> Replan
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => setEditing((v) => !v)}
            className="inline-flex items-center gap-1 rounded-xl border border-border px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-50"
          >
            <Pencil className="size-3" /> Edit Constraints
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void onAction(goal.goal_id, "cancel")}
            className="inline-flex items-center gap-1 rounded-xl border border-red-200 px-2.5 py-1.5 text-xs font-medium text-destructive hover:bg-red-50 disabled:opacity-50"
          >
            <XCircle className="size-3" /> Cancel Goal
          </button>
        </div>
      ) : null}
    </article>
  )
}
