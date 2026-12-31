"use client"

import { useState } from "react"
import { StatusPill, type StatusTone } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass, labelClass } from "@/components/ui/fields"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { humanize, shortDay } from "@/lib/labels"
import type { GoalStatus, SchedulingGoal } from "@/lib/chat-types"
import type { CreateGoalInput, GoalActionType } from "@/hooks/use-scheduling-goals"
import { formatPlanDuration } from "@/components/features/chat-ui/calendar-plan-presentation"

const STATUS_TONE: Record<GoalStatus, StatusTone> = {
  ACTIVE: "success",
  PAUSED: "warning",
  COMPLETED: "blue",
  EXPIRED: "neutral",
  CANCELLED: "neutral",
  BLOCKED: "error",
}

interface GoalCardItemProps {
  goal: SchedulingGoal
  busy: boolean
  onAction: (goalId: string, action: GoalActionType) => Promise<boolean>
  onUpdate: (goalId: string, patch: Partial<CreateGoalInput>) => Promise<boolean>
}

export function GoalCardItem({ goal, busy, onAction, onUpdate }: GoalCardItemProps) {
  const [editing, setEditing] = useState(false)
  const [targetHours, setTargetHours] = useState(String(goal.target_minutes / 60))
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
      ...(Math.round(hours * 60) !== goal.target_minutes && { target_minutes: Math.round(hours * 60) }),
      ...(deadline !== (goal.deadline_at?.slice(0, 10) ?? "") && {
        deadline_at: deadline ? new Date(`${deadline}T23:59:00`).toISOString() : null,
      }),
      priority: level,
    })
    if (ok) setEditing(false)
  }

  return (
    <article className="p-4 text-sm sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5">
        <div className="min-w-0">
          <h3 className="text-pretty text-base font-semibold leading-snug tracking-tight text-foreground">{goal.title}</h3>
          <p className="mt-0.5 text-aura-slate">
            {goal.deadline_at ? `Due ${shortDay(goal.deadline_at)}. ` : ""}Priority {goal.priority} of 5.
          </p>
        </div>
        <StatusPill tone={STATUS_TONE[goal.status]}>{humanize(goal.status)}</StatusPill>
      </div>
      {goal.description ? <p className="mt-2 max-w-prose text-pretty text-aura-slate">{goal.description}</p> : null}

      <div className="mt-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5">
          <p className="font-medium text-foreground">
            {formatPlanDuration(goal.completed_minutes)} of {formatPlanDuration(goal.target_minutes)} done
          </p>
          <p className="text-aura-slate">
            {formatPlanDuration(remaining)} left, {formatPlanDuration(goal.scheduled_minutes)} planned
          </p>
        </div>
        <div
          role="progressbar"
          aria-label={`Progress on ${goal.title}`}
          aria-valuenow={pct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="mt-2 h-2 overflow-hidden rounded-full bg-muted"
        >
          <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${pct}%` }} />
        </div>
      </div>

      {goal.event_refs && goal.event_refs.length > 0 ? (
        <ul aria-label="Planned sessions" className="mt-3 space-y-1 text-aura-navy-soft">
          {goal.event_refs.slice(0, 4).map((ev, idx) => (
            <li key={ev.event_id ?? idx} className="flex flex-wrap gap-x-3">
              {ev.date ? (
                <span className="font-medium tabular-nums">
                  {shortDay(ev.date)}
                  {ev.start_time && ev.end_time ? `, ${ev.start_time} to ${ev.end_time}` : ""}
                </span>
              ) : null}
              <span className="text-aura-slate">{ev.title ?? "Study session"}</span>
            </li>
          ))}
          {goal.event_refs.length > 4 ? <li className="text-quiet">and {goal.event_refs.length - 4} more</li> : null}
        </ul>
      ) : null}

      {editing ? (
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleSaveEdit(e)} className="mt-3 grid grid-cols-1 gap-3 rounded-xl bg-muted p-4 sm:grid-cols-3">
          <div>
            <label>
              <span className={labelClass}>Hours needed</span>
              <input {...field("hours")} type="number" min={0.01} step="any" max={200} value={targetHours} onChange={(e) => setTargetHours(e.target.value)} className={inputClass} />
            </label>
            <FieldError {...fieldError("hours")} />
          </div>
          <label>
            <span className={labelClass}>Deadline</span>
            <input type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} className={inputClass} />
          </label>
          <div>
            <label>
              <span className={labelClass}>Priority, 1 to 5</span>
              <input {...field("priority")} type="number" min={1} max={5} value={priority} onChange={(e) => setPriority(e.target.value)} className={inputClass} />
            </label>
            <FieldError {...fieldError("priority")} />
          </div>
          <div className="flex gap-2 sm:col-span-3">
            <Button type="submit" size="sm" disabled={busy}>Save</Button>
            <Button variant="ghost" size="sm" onClick={() => setEditing(false)}>Close</Button>
          </div>
        </form>
      ) : null}

      {isMutable ? (
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          {goal.status === "ACTIVE" ? (
            <Button variant="outline" size="sm" disabled={busy} onClick={() => void onAction(goal.goal_id, "pause")}>Pause</Button>
          ) : null}
          {goal.status === "PAUSED" ? (
            <Button size="sm" disabled={busy} onClick={() => void onAction(goal.goal_id, "resume")}>Resume</Button>
          ) : null}
          <Button variant="outline" size="sm" disabled={busy} onClick={() => void onAction(goal.goal_id, "replan")}>Replan</Button>
          <Button variant="outline" size="sm" disabled={busy} aria-expanded={editing} onClick={() => setEditing((v) => !v)}>Edit</Button>
          <Button variant="destructive" size="sm" disabled={busy} onClick={() => void onAction(goal.goal_id, "cancel")} className="sm:ml-auto">
            Cancel goal
          </Button>
        </div>
      ) : null}
    </article>
  )
}
