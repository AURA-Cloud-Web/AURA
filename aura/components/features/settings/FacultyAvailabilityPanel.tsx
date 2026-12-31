"use client"

import { useState } from "react"
import { Loader2, Plus, Trash2 } from "lucide-react"
import { ErrorNotice, StatusPill, Updating, type StatusTone } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass, labelClass } from "@/components/ui/fields"
import { MoreOptions } from "@/components/ui/more-options"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { shortDay } from "@/lib/labels"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { useFacultyAvailability } from "@/hooks/use-faculty-availability"
import type { AvailabilityRuleType, BookingPolicy } from "@/lib/chat-types"

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const

const RULE_LABELS: Record<AvailabilityRuleType, string> = {
  recurring_office_hours: "Office hours",
  one_time_available: "One time",
  unavailable: "Not available",
}

const RULE_TONE: Record<AvailabilityRuleType, StatusTone> = {
  recurring_office_hours: "success",
  one_time_available: "blue",
  unavailable: "error",
}

export function FacultyAvailabilityPanel({ enabled = true }: { enabled?: boolean }) {
  const {
    rules,
    policy,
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
    const ok = await savePolicy(policyDraft)
    if (ok) setPolicyDraft({})
  }

  if (!hasLoadedOnce && error) {
    return <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice>
  }
  if (!hasLoadedOnce) {
    return (
      <CardsSkeleton label="Loading faculty availability…" count={2} cardClassName="h-64" />
    )
  }

  return (
    <div className="space-y-5">
      {error ? <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice> : null}

      <section className="rounded-2xl border border-border bg-card p-4 sm:p-5">
        <div className="flex items-center gap-3">
          <h2 className="text-base font-semibold tracking-tight text-foreground">When students can meet you</h2>
          {refreshing ? <Updating /> : null}
        </div>
        <p className="mt-0.5 max-w-prose text-sm text-aura-slate">
          Students only see the times you publish here. An empty calendar never counts as free time.
        </p>

        {rules.length === 0 ? (
          <p className="mt-4 rounded-xl bg-muted px-4 py-3 text-sm text-aura-slate">
            No office hours or availability windows published yet.
          </p>
        ) : (
          <ul className="mt-4 divide-y divide-border border-y border-border text-sm">
            {rules.map((rule) => {
              const when =
                rule.rule_type === "recurring_office_hours"
                  ? rule.day || (typeof rule.day_of_week === "number" ? WEEKDAYS[rule.day_of_week] : "Every week")
                  : rule.date ? shortDay(rule.date) : "One day"
              return (
                <li key={rule.rule_id} className="flex items-center gap-3 py-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span className="font-semibold text-foreground">{when}, {rule.start_time} to {rule.end_time}</span>
                      <StatusPill tone={RULE_TONE[rule.rule_type]}>{RULE_LABELS[rule.rule_type]}</StatusPill>
                    </div>
                    <p className="mt-0.5 text-aura-slate">
                      {[rule.slot_duration_minutes ? `${rule.slot_duration_minutes} minutes each` : null, rule.location, rule.label].filter(Boolean).join(", ")}
                    </p>
                  </div>
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label={`Remove ${when} ${rule.start_time}`}
                    disabled={busyRuleId === rule.rule_id}
                    onClick={() => void deleteRule(rule)}
                    className="hover:text-destructive"
                  >
                    {busyRuleId === rule.rule_id ? <Loader2 className="animate-spin" /> : <Trash2 aria-hidden="true" />}
                  </Button>
                </li>
              )
            })}
          </ul>
        )}

        <h3 className="mb-3 mt-6 text-base font-semibold tracking-tight text-foreground">Add a time</h3>
        <form noValidate onChange={clearEdited} onSubmit={(e) => void handleAddRule(e)} className="text-sm">
          <div className="grid grid-cols-2 gap-3 max-sm:*:col-span-2 sm:grid-cols-2">
            <label>
              <span className={labelClass}>Type</span>
              <select
                value={ruleType}
                onChange={(e) => setRuleType(e.target.value as AvailabilityRuleType)}
                className={inputClass}
              >
                <option value="recurring_office_hours">Office hours, every week</option>
                <option value="one_time_available">Available once</option>
                <option value="unavailable">Not available</option>
              </select>
            </label>

            {ruleType === "recurring_office_hours" ? (
              <label>
                <span className={labelClass}>Day</span>
                <select
                  value={dayOfWeek}
                  onChange={(e) => setDayOfWeek(Number(e.target.value))}
                  className={inputClass}
                >
                  {WEEKDAYS.map((day, idx) => (
                    <option key={day} value={idx}>{day}</option>
                  ))}
                </select>
              </label>
            ) : (
              <div>
                <label>
                  <span className={labelClass}>Date</span>
                  <input
                    {...field("date")}
                    type="date"
                    value={date}
                    onChange={(e) => setDate(e.target.value)}
                    className={inputClass}
                  />
                </label>
                <FieldError {...fieldError("date")} />
              </div>
            )}

            <div className="max-sm:!col-span-1">
              <label>
                <span className={labelClass}>From</span>
                <input {...field("start")} type="time" value={startTime} onChange={(e) => { setStartTime(e.target.value); clear("end") }} className={inputClass} />
              </label>
              <FieldError {...fieldError("start")} />
            </div>
            <div className="max-sm:!col-span-1">
              <label>
                <span className={labelClass}>Until</span>
                <input {...field("end")} type="time" value={endTime} onChange={(e) => setEndTime(e.target.value)} className={inputClass} />
              </label>
              <FieldError {...fieldError("end")} />
            </div>
            <div>
              <label>
                <span className={labelClass}>Minutes for each student</span>
                <input {...field("slot")} type="number" min={10} max={240} step={5} value={slotMinutes} onChange={(e) => setSlotMinutes(e.target.value)} className={inputClass} />
              </label>
              <FieldError {...fieldError("slot")} />
            </div>
            <label>
              <span className={labelClass}>Room (optional)</span>
              <input type="text" value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Faculty Block 2, Room 214" className={inputClass} />
            </label>
            <div>
              <label>
                <span className={labelClass}>Meeting link (optional)</span>
                <input {...field("link")} type="url" value={meetingLink} onChange={(e) => setMeetingLink(e.target.value)} placeholder="https://meet.google.com/..." className={inputClass} />
              </label>
              <FieldError {...fieldError("link")} />
            </div>
            <label>
              <span className={labelClass}>Note for students (optional)</span>
              <input type="text" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="BTP & Project Advising" className={inputClass} />
            </label>
          </div>
          <Button type="submit" disabled={saving} className="mt-4"><Plus aria-hidden="true" /> Add this time</Button>
        </form>
      </section>

      <form onSubmit={(e) => void handleSavePolicy(e)} className="rounded-2xl border border-border bg-card p-4 text-sm sm:p-5">
        <h2 className="text-base font-semibold tracking-tight text-foreground">Booking rules</h2>
        <p className="mb-4 mt-0.5 text-sm text-aura-slate">AURA follows these whenever a student asks to meet you.</p>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label>
            <span className={labelClass}>Usual length, minutes</span>
            <input type="number" min={15} max={480} step={5} value={activePolicy.default_duration_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, default_duration_minutes: Number(e.target.value) || 30 }))} className={inputClass} />
          </label>
          <label>
            <span className={labelClass}>Working hours</span>
            <div className="flex items-center gap-1.5">
              <input aria-label="Working hours start" type="time" value={activePolicy.working_hours_start} onChange={(e) => setPolicyDraft((p) => ({ ...p, working_hours_start: e.target.value }))} className={inputClass} />
              <span className="text-aura-slate">to</span>
              <input aria-label="Working hours end" type="time" value={activePolicy.working_hours_end} onChange={(e) => setPolicyDraft((p) => ({ ...p, working_hours_end: e.target.value }))} className={inputClass} />
            </div>
          </label>
        </div>

        <div className="mt-4">
          <MoreOptions label="Notice and limits" hint="Gaps, how early and how far ahead">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label>
                <span className={labelClass}>Gap between meetings, minutes</span>
                <input type="number" min={0} max={120} step={5} value={activePolicy.buffer_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, buffer_minutes: Number(e.target.value) || 0 }))} className={inputClass} />
              </label>
              <label>
                <span className={labelClass}>Shortest notice, minutes</span>
                <input type="number" min={0} max={10080} step={15} value={activePolicy.min_notice_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, min_notice_minutes: Number(e.target.value) || 0 }))} className={inputClass} />
              </label>
              <label>
                <span className={labelClass}>How far ahead, days</span>
                <input type="number" min={1} max={180} value={activePolicy.max_horizon_days} onChange={(e) => setPolicyDraft((p) => ({ ...p, max_horizon_days: Number(e.target.value) || 14 }))} className={inputClass} />
              </label>
              <label>
                <span className={labelClass}>Last time to cancel, minutes before</span>
                <input type="number" min={0} max={10080} step={15} value={activePolicy.cancellation_deadline_minutes} onChange={(e) => setPolicyDraft((p) => ({ ...p, cancellation_deadline_minutes: Number(e.target.value) || 0 }))} className={inputClass} />
              </label>
            </div>
          </MoreOptions>
        </div>

        <label className="mt-4 flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            checked={activePolicy.auto_confirm_office_hours}
            onChange={(e) => setPolicyDraft((p) => ({ ...p, auto_confirm_office_hours: e.target.checked }))}
            className="mt-0.5 size-4 accent-primary"
          />
          <span>
            <span className="block font-medium text-foreground">Confirm requests in my office hours for me</span>
            <span className="block text-aura-slate">When this is off, you confirm every request yourself.</span>
          </span>
        </label>

        <Button type="submit" disabled={saving} className="mt-5">
          {saving ? <Loader2 className="animate-spin" /> : null} Save booking rules
        </Button>
      </form>
    </div>
  )
}
