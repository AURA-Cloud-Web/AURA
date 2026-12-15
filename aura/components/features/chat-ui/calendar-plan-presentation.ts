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
    badgeClass: "border-blue-200 bg-blue-50 text-[#1d4ed8]",
    borderClass: "border-blue-200 bg-[#f6f9ff]",
    iconClass: "text-[#2563eb]",
  },
  waiting_for_clarification: {
    label: "Waiting for clarification",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-700",
    borderClass: "border-sky-200 bg-sky-50/40",
    iconClass: "text-sky-600",
  },
  waiting_for_confirmation: {
    label: "Waiting for confirmation",
    badgeClass: "border-blue-200 bg-blue-50 text-[#1d4ed8]",
    borderClass: "border-blue-200 bg-[#f6f9ff]",
    iconClass: "text-[#2563eb]",
  },
  approval_required: {
    label: "Approval required",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    borderClass: "border-amber-200 bg-amber-50/40",
    iconClass: "text-amber-600",
  },
  executing: {
    label: "Executing",
    badgeClass: "border-blue-200 bg-blue-50 text-[#1d4ed8]",
    borderClass: "border-blue-200 bg-[#f6f9ff]",
    iconClass: "text-[#2563eb] animate-spin",
  },
  verifying: {
    label: "Verifying",
    badgeClass: "border-blue-200 bg-blue-50 text-[#1d4ed8]",
    borderClass: "border-blue-200 bg-[#f6f9ff]",
    iconClass: "text-[#2563eb] animate-spin",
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
    badgeClass: "border-red-200 bg-red-50 text-red-700",
    borderClass: "border-red-200 bg-red-50/40",
    iconClass: "text-red-600",
  },
  cancelled: {
    label: "Cancelled",
    badgeClass: "border-[#dce6f7] bg-[#f4f8ff] text-[#566a8f]",
    borderClass: "border-[#dce6f7] bg-[#f8fbff]",
    iconClass: "text-[#64748b]",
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
    return "border-red-200 bg-red-50 text-red-700"
  }
  return "border-amber-200 bg-amber-50 text-amber-800"
}

export function formatCalendarDest(calendarId?: string): string {
  if (!calendarId || calendarId === "primary") return "Primary calendar"
  return calendarId
}
