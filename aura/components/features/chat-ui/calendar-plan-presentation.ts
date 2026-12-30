import type { StatusTone } from "@/components/ui/aura-primitives"
import type { CalendarActionData, CalendarPlanPhase } from "@/lib/chat-types"
import { humanize } from "@/lib/labels"

export interface PhaseMeta {
  label: string
  tone: StatusTone
}

export const PHASE_META: Record<CalendarPlanPhase, PhaseMeta> = {
  plan_ready: { label: "Ready for your OK", tone: "blue" },
  waiting_for_clarification: { label: "Needs an answer", tone: "warning" },
  waiting_for_confirmation: { label: "Waiting for your OK", tone: "blue" },
  approval_required: { label: "Needs your OK", tone: "warning" },
  executing: { label: "Updating your calendar", tone: "blue" },
  verifying: { label: "Checking your calendar", tone: "blue" },
  completed: { label: "Done", tone: "success" },
  partially_completed: { label: "Partly done", tone: "warning" },
  partial_failure: { label: "Partly done", tone: "warning" },
  failed: { label: "Did not work", tone: "error" },
  cancelled: { label: "Cancelled", tone: "neutral" },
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

export function conflictStatus(status: string): { label: string; tone: StatusTone } {
  const s = status.toLowerCase()
  if (s === "clear" || s === "no_conflict" || s === "none" || s === "ok") return { label: "No clash", tone: "success" }
  if (s.includes("conflict") || s === "blocked") return { label: "Clashes", tone: "error" }
  return { label: humanize(status), tone: "warning" }
}

export function formatCalendarDest(calendarId?: string): string {
  if (!calendarId || calendarId === "primary") return "your main calendar"
  return calendarId
}
