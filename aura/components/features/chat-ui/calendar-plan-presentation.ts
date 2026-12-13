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
    badgeClass: "border-theme-yellow/30 bg-theme-yellow/15 text-theme-yellow",
    borderClass: "border-theme-yellow/20 bg-theme-yellow/5",
    iconClass: "text-theme-yellow",
  },
  waiting_for_clarification: {
    label: "Waiting for clarification",
    badgeClass: "border-aura-sky/30 bg-aura-sky/15 text-aura-sky",
    borderClass: "border-aura-sky/25 bg-aura-sky/5",
    iconClass: "text-aura-sky",
  },
  waiting_for_confirmation: {
    label: "Waiting for confirmation",
    badgeClass: "border-theme-yellow/30 bg-theme-yellow/15 text-theme-yellow",
    borderClass: "border-theme-yellow/20 bg-theme-yellow/5",
    iconClass: "text-theme-yellow",
  },
  approval_required: {
    label: "Approval required",
    badgeClass: "border-theme-yellow/30 bg-theme-yellow/15 text-theme-yellow",
    borderClass: "border-theme-yellow/20 bg-theme-yellow/5",
    iconClass: "text-theme-yellow",
  },
  executing: {
    label: "Executing",
    badgeClass: "border-theme-yellow/30 bg-theme-yellow/15 text-theme-yellow",
    borderClass: "border-theme-yellow/20 bg-theme-yellow/5",
    iconClass: "text-theme-yellow animate-spin",
  },
  verifying: {
    label: "Verifying",
    badgeClass: "border-theme-yellow/30 bg-theme-yellow/15 text-theme-yellow",
    borderClass: "border-theme-yellow/20 bg-theme-yellow/5",
    iconClass: "text-theme-yellow animate-spin",
  },
  completed: {
    label: "Completed",
    badgeClass: "border-green-500/30 bg-green-500/15 text-green-400",
    borderClass: "border-green-500/20 bg-green-500/5",
    iconClass: "text-green-400",
  },
  partially_completed: {
    label: "Partially completed",
    badgeClass: "border-amber-500/30 bg-amber-500/15 text-amber-300",
    borderClass: "border-amber-500/25 bg-amber-500/5",
    iconClass: "text-amber-300",
  },
  partial_failure: {
    label: "Partial failure",
    badgeClass: "border-amber-500/30 bg-amber-500/15 text-amber-300",
    borderClass: "border-amber-500/25 bg-amber-500/5",
    iconClass: "text-amber-300",
  },
  failed: {
    label: "Failed",
    badgeClass: "border-theme-red/30 bg-theme-red/15 text-theme-red",
    borderClass: "border-theme-red/20 bg-theme-red/5",
    iconClass: "text-theme-red",
  },
  cancelled: {
    label: "Cancelled",
    badgeClass: "border-neutral-600/40 bg-neutral-700/30 text-neutral-300",
    borderClass: "border-theme-gray-light bg-theme-gray/50",
    iconClass: "text-neutral-400",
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
    return "border-green-500/25 bg-green-500/10 text-green-400"
  }
  if (s.includes("conflict") || s === "blocked") {
    return "border-theme-red/30 bg-theme-red/10 text-theme-red"
  }
  return "border-amber-500/30 bg-amber-500/10 text-amber-300"
}

export function formatCalendarDest(calendarId?: string): string {
  if (!calendarId || calendarId === "primary") return "Primary calendar"
  return calendarId
}
