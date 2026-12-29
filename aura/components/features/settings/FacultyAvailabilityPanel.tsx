"use client"

import { useState } from "react"
import { AlertTriangle, CalendarClock, Loader2, Plus, ShieldCheck, Trash2 } from "lucide-react"
import { FieldError } from "@/components/ui/field-error"
import { MoreOptions } from "@/components/ui/more-options"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { useFacultyAvailability } from "@/hooks/use-faculty-availability"
import type { AvailabilityRuleType, BookingPolicy } from "@/lib/chat-types"

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const

const RULE_LABELS: Record<AvailabilityRuleType, string> = {
  recurring_office_hours: "Office Hours",
  one_time_available: "One-Time Slot",
  unavailable: "Unavailable",
}

const RULE_BADGE: Record<AvailabilityRuleType, string> = {
  recurring_office_hours: "border-emerald-200 bg-emerald-50 text-emerald-700",
  one_time_available: "border-blue-200 bg-accent text-aura-cobalt",
  unavailable: "border-red-200 bg-red-50 text-destructive",
}

export function FacultyAvailabilityPanel({ enabled = true }: { enabled?: boolean }) {
  const {
    rules,
    policy,
    loading,
    hasLoadedOnce,
    refreshing,
    saving,
    busyRuleId,
    error,
    refetch,
    saveRule,
    deleteRule,
    savePolicy,
  } = useFacultyAvailability({ enabled })

  const [ruleType, setRuleType] = useState<AvailabilityRuleType>("recurring_office_hours")
  const [dayOfWeek, setDayOfWeek] = useState(0)
  const [date, setDate] = useState("")
  const [startTime, setStartTime] = useState("14:00")
  const [endTime, setEndTime] = useState("16:00")
  const [slotMinutes, setSlotMinutes] = useState("30")
  const [location, setLocation] = useState("")
  const [meetingLink, setMeetingLink] = useState("")
  const [label, setLabel] = useState("")
  const { show, clear, clearEdited, field, error: fieldError } = useFieldErrors<"date" | "start" | "end" | "slot" | "link">()
  const [policyDraft, setPolicyDraft] = useState<Partial<BookingPolicy>>({})

  const activePolicy: BookingPolicy = { ...policy, ...policyDraft }

  const handleAddRule = async (e: React.FormEvent) => {
    e.preventDefault()
    const minutes = Number(slotMinutes)
    if (!show({
      date: ruleType !== "recurring_office_hours" && !date ? "Select a specific date for one-time or unavailable blocks." : undefined,
      start: !startTime ? "Pick a start time." : undefined,
      end: !endTime ? "Pick an end time." : startTime && startTime >= endTime ? "End time must be after start time." : undefined,
      slot: !(minutes >= 10 && minutes <= 240) ? "Slot duration must be between 10 and 240 minutes." : undefined,
      link: meetingLink.trim() && !/^https?:\/\/\S+$/i.test(meetingLink.trim()) ? "Enter a full link that starts with https://" : undefined,
    })) return
    const ok = await saveRule({
      rule_type: ruleType,
      day_of_week: ruleType === "recurring_office_hours" ? dayOfWeek : null,
      day: ruleType === "recurring_office_hours" ? WEEKDAYS[dayOfWeek] : null,
      date: ruleType === "recurring_office_hours" ? null : date,
      start_time: startTime,
      end_time: endTime,
      slot_duration_minutes: minutes,
      location: location.trim() || null,
      meeting_link: meetingLink.trim() || null,
      label: label.trim() || null,
      is_active: true,
    })
    if (ok) {
      setLabel("")
      setLocation("")
      setMeetingLink("")
    }
  }

  const handleSavePolicy = async (e: React.FormEvent) => {
    e.preventDefault()
    const ok = await savePolicy(activePolicy)
    if (ok) setPolicyDraft({})
  }

  if (loading && !hasLoadedOnce) {
    return (
      <CardsSkeleton label="Loading faculty availability…" count={2} className="mt-6 space-y-6" cardClassName="h-64" />
    )
  }

  return (
    <div className="mt-6 space-y-6">
      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3.5 text-xs text-destructive">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2 hover:text-foreground">
            Retry
          </button>
        </div>
      ) : null}

      <section className="rounded-2xl border border-border bg-card p-6 shadow-2xl backdrop-blur-xl">
        <div className="mb-4">
          <h2 className="flex items-center gap-2 text-base font-bold text-foreground">
            <CalendarClock className="size-4 text-aura-cobalt" />
            Office Hours &amp; Availability Windows
            {refreshing ? <Loader2 className="size-3.5 animate-spin text-aura-slate" /> : null}
          </h2>
          <p className="mt-1 text-xs text-aura-slate">
            Only published office hours and open windows are shown to students. AURA never assumes an empty calendar means you are free.
          </p>
        </div>

        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleAddRule(e)} className="rounded-xl border border-border bg-aura-surface-subtle p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-aura-navy-soft">Window Type</span>
              <select
                value={ruleType}
                onChange={(e) => setRuleType(e.target.value as AvailabilityRuleType)}
                className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground"
              >
                <option value="recurring_office_hours">Recurring Office Hours</option>
                <option value="one_time_available">One-Time Availability</option>
                <option value="unavailable">Unavailable / Blockout</option>
              </select>
            </label>

            {ruleType === "recurring_office_hours" ? (
              <label className="text-xs">
                <span className="mb-1 block font-semibold text-aura-navy-soft">Day of Week</span>
                <select
                  value={dayOfWeek}
                  onChange={(e) => setDayOfWeek(Number(e.target.value))}
                  className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground"
                >
                  {WEEKDAYS.map((day, idx) => (
                    <option key={day} value={idx}>{day}</option>
                  ))}
                </select>
              </label>
            ) : (
              <div className="text-xs">
                <label>
                  <span className="mb-1 block font-semibold text-aura-navy-soft">Date</span>
                  <input
                    {...field("date")}
                    type="date"
                    value={date}
                    onChange={(e) => setDate(e.target.value)}
                    className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground"
                  />
                </label>
                <FieldError {...fieldError("date")} />
              </div>
            )}

            <div className="text-xs">
              <label>
                <span className="mb-1 block font-semibold text-aura-navy-soft">Start Time</span>
                <input {...field("start")} type="time" value={startTime} onChange={(e) => { setStartTime(e.target.value); clear("end") }} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <FieldError {...fieldError("start")} />
            </div>
            <div className="text-xs">
              <label>
                <span className="mb-1 block font-semibold text-aura-navy-soft">End Time</span>
                <input {...field("end")} type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <FieldError {...fieldError("end")} />
            </div>
            <div className="text-xs">
              <label>
                <span className="mb-1 block font-semibold text-aura-navy-soft">Slot Duration (min)</span>
                <input {...field("slot")} type="number" min={10} max={240} step={5} value={slotMinutes} onChange={(e) => setSlotMinutes(e.target.value)} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <FieldError {...fieldError("slot")} />
            </div>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-aura-navy-soft">Office / Room (optional)</span>
              <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="e.g. Faculty Block 2, Room 214" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
            </label>
            <div className="text-xs">
              <label>
                <span className="mb-1 block font-semibold text-aura-navy-soft">Meeting Link (optional)</span>
                <input {...field("link")} type="url" value={meetingLink} onChange={(e) => setMeetingLink(e.target.value)} placeholder="https://meet.google.com/..." className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
              </label>
              <FieldError {...fieldError("link")} />
            </div>
            <label className="text-xs">
              <span className="mb-1 block font-semibold text-aura-navy-soft">Label / Note (optional)</span>
              <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. BTP & Project Advising" className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground placeholder:text-quiet" />
            </label>
          </div>
          <button
            type="submit"
            disabled={saving}
            className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-primary px-4 py-2 text-xs font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            <Plus className="size-3.5" /> Add Availability Window
          </button>
        </form>

        <div className="mt-4 space-y-2">
          {rules.length === 0 ? (
            <p className="rounded-xl border border-border bg-aura-canvas/25 p-4 text-center text-xs text-aura-slate">
              No office hours or availability windows published yet.
            </p>
          ) : (
            rules.map((rule) => {
              const when =
                rule.rule_type === "recurring_office_hours"
                  ? rule.day || (typeof rule.day_of_week === "number" ? WEEKDAYS[rule.day_of_week] : "Weekly")
                  : rule.date || "Scheduled date"
              return (
                <div key={rule.rule_id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-aura-surface-subtle px-3.5 py-2.5 text-xs">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={cn("rounded-full border px-2 py-0.5 text-[10px] font-semibold", RULE_BADGE[rule.rule_type])}>
                        {RULE_LABELS[rule.rule_type]}
                      </span>
                      <span className="font-semibold text-foreground">{when} · {rule.start_time}–{rule.end_time}</span>
                      {rule.slot_duration_minutes ? <span className="text-aura-slate">({rule.slot_duration_minutes}m slots)</span> : null}
                    </div>
                    {(rule.label || rule.location) ? (
                      <p className="mt-1 text-aura-slate">{[rule.label, rule.location].filter(Boolean).join(" · ")}</p>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    aria-label={`Remove ${when} ${rule.start_time}`}
                    disabled={busyRuleId === rule.rule_id}
                    onClick={() => void deleteRule(rule)}
                    className="rounded-lg p-1.5 text-aura-slate hover:bg-red-50 hover:text-destructive disabled:opacity-50"
                  >
                    {busyRuleId === rule.rule_id ? <Loader2 className="size-3.5 animate-spin" /> : <Trash2 className="size-3.5" />}
                  </button>
                </div>
              )
            })
          )}
        </div>
      </section>

      <form onSubmit={(e) => void handleSavePolicy(e)} className="rounded-2xl border border-border bg-card p-6 shadow-2xl backdrop-blur-xl">
        <h2 className="mb-1 flex items-center gap-2 text-base font-bold text-foreground">
          <ShieldCheck className="size-4 text-aura-cobalt" />
          Appointment Policy &amp; Notice Rules
        </h2>
        <p className="mb-4 text-xs text-aura-slate">
          Enforced deterministically whenever students request appointments with you.
        </p>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="text-xs">
            <span className="mb-1 block font-semibold text-aura-navy-soft">Default Duration (min)</span>
            <input type="number" min={15} max={480} step={5} value={activePolicy.default_duration_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, default_duration_minutes: Number(e.target.value) || 30 }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
          </label>
          <label className="text-xs">
            <span className="mb-1 block font-semibold text-aura-navy-soft">Working Hours</span>
            <div className="flex items-center gap-1.5">
              <input aria-label="Working hours start" type="time" value={activePolicy.working_hours_start} onChange={(e) => setPolicyDraft((p) => ({ ...p, working_hours_start: e.target.value }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-2 py-2 text-xs text-foreground" />
              <span className="text-aura-slate">–</span>
              <input aria-label="Working hours end" type="time" value={activePolicy.working_hours_end} onChange={(e) => setPolicyDraft((p) => ({ ...p, working_hours_end: e.target.value }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-2 py-2 text-xs text-foreground" />
            </div>
          </label>
        </div>

        <div className="mt-4">
          <MoreOptions label="Notice and limits" hint="Gaps, how early and how far ahead">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="text-xs">
                <span className="mb-1 block font-semibold text-aura-navy-soft">Buffer Between Meetings (min)</span>
                <input type="number" min={0} max={120} step={5} value={activePolicy.buffer_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, buffer_minutes: Number(e.target.value) || 0 }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <label className="text-xs">
                <span className="mb-1 block font-semibold text-aura-navy-soft">Min Booking Notice (min)</span>
                <input type="number" min={0} max={10080} step={15} value={activePolicy.min_notice_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, min_notice_minutes: Number(e.target.value) || 0 }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <label className="text-xs">
                <span className="mb-1 block font-semibold text-aura-navy-soft">Max Booking Horizon (days)</span>
                <input type="number" min={1} max={180} value={activePolicy.max_horizon_days} onChange={(e) => setPolicyDraft((p) => ({ ...p, max_horizon_days: Number(e.target.value) || 14 }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
              <label className="text-xs">
                <span className="mb-1 block font-semibold text-aura-navy-soft">Cancel Cutoff (min before)</span>
                <input type="number" min={0} max={10080} step={15} value={activePolicy.cancellation_deadline_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, cancellation_deadline_minutes: Number(e.target.value) || 0 }))} className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-foreground" />
              </label>
            </div>
          </MoreOptions>
        </div>

        <label className="mt-4 flex items-center gap-2.5 rounded-xl border border-border bg-aura-surface-subtle p-3 text-xs text-aura-navy-soft">
          <input
            type="checkbox"
            checked={activePolicy.auto_confirm_office_hours}
            onChange={(e) => setPolicyDraft((p) => ({ ...p, auto_confirm_office_hours: e.target.checked }))}
            className="size-4 accent-theme-yellow"
          />
          <span>
            Auto-confirm student requests inside published office hours (off by default — requires your confirmation)
          </span>
        </label>

        <button
          type="submit"
          disabled={saving}
          className="mt-4 flex w-full items-center justify-center gap-2 rounded-xl bg-primary py-2.5 text-sm font-bold text-primary-foreground hover:bg-action-hover transition-opacity hover:opacity-90 disabled:opacity-60"
        >
          {saving ? <Loader2 className="size-4 animate-spin" /> : null}
          Save Booking Policy
        </button>
      </form>
    </div>
  )
}
