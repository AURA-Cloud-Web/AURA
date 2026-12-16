import type { CalendarActionData, CalendarPlanPhase } from "@/lib/chat-types"

export interface PhaseMeta {
  label: string
  badgeClass: string
  borderClass: string
  iconClass: string
}

export const PHASE_META: Record<CalendarPlanPhase, PhaseMeta> = {
  plan_ready: {
    label: "Plan ready",
    badgeClass: "border-blue-200 bg-blue-50 text-aura-cobalt-hover",
    borderClass: "border-blue-200 bg-aura-surface-subtle",
    iconClass: "text-aura-cobalt",
  },
  waiting_for_clarification: {
    label: "Waiting for clarification",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-700",
    borderClass: "border-sky-200 bg-sky-50/40",
    iconClass: "text-sky-600",
  },
  waiting_for_confirmation: {
    label: "Waiting for confirmation",
    badgeClass: "border-blue-200 bg-blue-50 text-aura-cobalt-hover",
    borderClass: "border-blue-200 bg-aura-surface-subtle",
    iconClass: "text-aura-cobalt",
  },
  approval_required: {
    label: "Approval required",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    borderClass: "border-amber-200 bg-amber-50/40",
    iconClass: "text-amber-600",
  },
  executing: {
    label: "Executing",
    badgeClass: "border-blue-200 bg-blue-50 text-aura-cobalt-hover",
    borderClass: "border-blue-200 bg-aura-surface-subtle",
    iconClass: "text-aura-cobalt animate-spin",
  },
  verifying: {
    label: "Verifying",
    badgeClass: "border-blue-200 bg-blue-50 text-aura-cobalt-hover",
    borderClass: "border-blue-200 bg-aura-surface-subtle",
    iconClass: "text-aura-cobalt animate-spin",
  },
  completed: {
    label: "Completed",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700",
    borderClass: "border-emerald-200 bg-emerald-50/40",
    iconClass: "text-emerald-600",
  },
  partially_completed: {
    label: "Partially completed",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    borderClass: "border-amber-200 bg-amber-50/40",
    iconClass: "text-amber-600",
  },
  partial_failure: {
    label: "Partial failure",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    borderClass: "border-amber-200 bg-amber-50/40",
    iconClass: "text-amber-600",
  },
  failed: {
    label: "Failed",
    badgeClass: "border-red-200 bg-red-50 text-destructive",
    borderClass: "border-red-200 bg-red-50/40",
    iconClass: "text-destructive",
  },
  cancelled: {
    label: "Cancelled",
    badgeClass: "border-border bg-muted text-aura-slate",
    borderClass: "border-border bg-aura-surface-subtle",
    iconClass: "text-quiet",
  },
}

export function resolvePlanPhase(action: CalendarActionData): CalendarPlanPhase {
  if (action.phase && action.phase in PHASE_META) return action.phase
  if (action.status === "confirmed") return "completed"
  if (action.status === "failed") return "failed"
  return "plan_ready"
}

export function formatPlanDuration(minutes: number): string {
  if (minutes < 60) return `${minutes} min`
  const h = Math.floor(minutes / 60)
  const m = minutes % 60
  return m === 0 ? `${h}h` : `${h}h ${m}m`
}

export function conflictBadgeClass(status: string): string {
  const s = status.toLowerCase()
  if (s === "clear" || s === "no_conflict" || s === "none" || s === "ok") {
    return "border-emerald-200 bg-emerald-50 text-emerald-700"
  }
  if (s.includes("conflict") || s === "blocked") {
    return "border-red-200 bg-red-50 text-destructive"
  }
  return "border-amber-200 bg-amber-50 text-amber-800"
}

export function formatCalendarDest(calendarId?: string): string {
  if (!calendarId || calendarId === "primary") return "Primary calendar"
  return calendarId
}
