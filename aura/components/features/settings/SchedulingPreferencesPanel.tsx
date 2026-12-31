"use client"

import { useState } from "react"
import { Loader2, Plus, X } from "lucide-react"
import { inputClass, labelClass } from "@/components/ui/fields"
import { ErrorNotice, Updating } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { MoreOptions } from "@/components/ui/more-options"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { humanize } from "@/lib/labels"
import { cn } from "@/lib/utils"
import { useSchedulingPreferences } from "@/hooks/use-scheduling-preferences"
import type { SchedulingPreferences } from "@/lib/chat-types"
import { AutomationPolicySelector } from "./AutomationPolicySelector"

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const

export function SchedulingPreferencesPanel({ enabled = true }: { enabled?: boolean }) {
  const {
    preferences,
    policy,
    hasLoadedOnce,
    refreshing,
    saving,
    error,
    refetch,
    savePreferences,
    resetPreferences,
    resetLearnedPreferences,
    updateAutomationPolicy,
    disableAutomation,
  } = useSchedulingPreferences({ enabled })

  const [edits, setEdits] = useState<Partial<SchedulingPreferences>>({})
  const [blockDay, setBlockDay] = useState("")
  const [blockStart, setBlockStart] = useState("22:00")
  const [blockEnd, setBlockEnd] = useState("23:30")
  const [blockReason, setBlockReason] = useState("")

  const draft: SchedulingPreferences = { ...preferences, ...edits }
  const setDraft = (updater: (prev: SchedulingPreferences) => SchedulingPreferences) => {
    setEdits((prevEdits) => updater({ ...preferences, ...prevEdits }))
  }

  const primaryWindow = draft.preferred_windows[0] ?? { start_time: "18:00", end_time: "21:00" }

  const toggleDay = (day: string) => {
    setDraft((prev) => {
      const exists = prev.preferred_days.includes(day)
      const preferred_days = exists
        ? prev.preferred_days.filter((d) => d !== day)
        : [...prev.preferred_days, day]
      return { ...prev, preferred_days }
    })
  }

  const updatePrimaryWindow = (key: "start_time" | "end_time", value: string) => {
    setDraft((prev) => ({
      ...prev,
      preferred_windows: [{ ...primaryWindow, [key]: value }, ...prev.preferred_windows.slice(1)],
    }))
  }

  const addBlockedWindow = () => {
    if (!blockStart || !blockEnd || blockStart >= blockEnd) return
    setDraft((prev) => ({
      ...prev,
      blocked_windows: [
        ...prev.blocked_windows,
        {
          day: blockDay || null,
          start_time: blockStart,
          end_time: blockEnd,
          reason: blockReason.trim() || null,
        },
      ],
    }))
    setBlockReason("")
  }

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault()
    void savePreferences(draft).then((ok) => {
      if (ok) setEdits({})
    })
  }

  const handleResetDefaults = () => {
    setEdits({})
    void resetPreferences()
  }

  if (!hasLoadedOnce && error) {
    return <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice>
  }
  if (!hasLoadedOnce) {
    return (
      <CardsSkeleton label="Loading scheduling preferences…" count={2} cardClassName="h-64" />
    )
  }

  const numField = (
    label: string,
    val: number,
    min: number,
    max: number,
    step: number,
    onChange: (n: number) => void,
  ) => (
    <label className="block">
      <span className={`${labelClass} truncate`}>{label}</span>
      <div>
        <input
          type="number"
          min={min}
          max={max}
          step={step}
          value={val}
          onChange={(e) => onChange(Number(e.target.value) || min)}
          className={inputClass}
        />
      </div>
    </label>
  )

  return (
    <div className="space-y-4">
      {error ? <ErrorNotice onRetry={() => void refetch()}>{error}</ErrorNotice> : null}

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        <form
          onSubmit={handleSave}
          className="rounded-2xl border border-border bg-card p-4 sm:p-5 lg:col-span-7"
        >
          <div className="mb-5 flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="flex items-center gap-3">
                <h2 className="text-base font-semibold tracking-tight text-foreground">Study times</h2>
                {refreshing ? <Updating /> : null}
              </div>
              <p className="mt-0.5 text-sm text-aura-slate">AURA uses these when it plans your study sessions.</p>
            </div>
            <Button variant="ghost" size="sm" className="max-sm:-ml-3" disabled={saving} onClick={handleResetDefaults}>Reset to defaults</Button>
          </div>

          <div className="space-y-5">
            <div className="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
              <div className="min-w-0 flex-1">
                <span className={labelClass}>Study days</span>
                <div className="grid grid-cols-7 gap-1 sm:flex sm:flex-wrap sm:gap-1.5">
                  {WEEKDAYS.map((day) => {
                    const active = draft.preferred_days.includes(day)
                    return (
                      <button
                        key={day}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleDay(day)}
                        className={cn(
                          "h-9 rounded-lg border text-sm sm:min-w-11 sm:px-2 font-medium transition-colors",
                          active
                            ? "border-hover-line bg-accent text-accent-foreground"
                            : "border-border text-aura-slate hover:border-input hover:text-foreground",
                        )}
                      >
                        {day.slice(0, 3)}
                      </button>
                    )
                  })}
                </div>
              </div>

              <label className="block sm:w-40">
                <span className={labelClass}>Best time of day</span>
                <select
                  value={draft.morning_evening_bias}
                  onChange={(e) =>
                    setDraft((p) => ({
                      ...p,
                      morning_evening_bias: e.target.value as SchedulingPreferences["morning_evening_bias"],
                    }))
                  }
                  className={inputClass}
                >
                  <option value="morning">Morning</option>
                  <option value="afternoon">Afternoon</option>
                  <option value="evening">Evening</option>
                  <option value="neutral">No preference</option>
                </select>
              </label>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:max-w-sm">
              <label>
                <span className={labelClass}>Study from</span>
                <input type="time" value={primaryWindow.start_time} onChange={(e) => updatePrimaryWindow("start_time", e.target.value)} className={inputClass} />
              </label>
              <label>
                <span className={labelClass}>Study until</span>
                <input type="time" value={primaryWindow.end_time} onChange={(e) => updatePrimaryWindow("end_time", e.target.value)} className={inputClass} />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-aura-navy-soft">
              <label className="flex min-h-10 cursor-pointer items-center gap-2.5">
                <input
                  type="checkbox"
                  checked={draft.avoid_late_night}
                  onChange={(e) => setDraft((p) => ({ ...p, avoid_late_night: e.target.checked }))}
                  className="size-4 accent-primary"
                />
                Nothing late at night
              </label>
              {draft.avoid_late_night ? (
                <label className="flex items-center gap-2">
                  after
                  <select
                    value={draft.late_night_cutoff_hour}
                    onChange={(e) => setDraft((p) => ({ ...p, late_night_cutoff_hour: Number(e.target.value) }))}
                    className={`${inputClass} w-auto`}
                  >
                    {[18, 19, 20, 21, 22, 23].map((hour) => <option key={hour} value={hour}>{hour}:00</option>)}
                  </select>
                </label>
              ) : null}
            </div>

            <MoreOptions label="Session limits" hint="Length, breaks and how many a day">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {numField("Session, minutes", draft.preferred_session_minutes, 15, 240, 15, (n) =>
                setDraft((p) => ({ ...p, preferred_session_minutes: n })),
              )}
              {numField("Study a day, minutes", draft.max_daily_study_minutes, 30, 720, 30, (n) =>
                setDraft((p) => ({ ...p, max_daily_study_minutes: n })),
              )}
              {numField("Sessions a day", draft.max_sessions_per_day, 1, 8, 1, (n) =>
                setDraft((p) => ({ ...p, max_sessions_per_day: n })),
              )}
              {numField("Break, minutes", draft.min_break_minutes, 0, 120, 5, (n) =>
                setDraft((p) => ({ ...p, min_break_minutes: n })),
              )}
              {numField("Gap from classes, minutes", draft.lecture_buffer_minutes, 0, 90, 5, (n) =>
                setDraft((p) => ({ ...p, lecture_buffer_minutes: n })),
              )}
            </div>
            </MoreOptions>

            <fieldset>
              <legend className={labelClass}>Never plan anything at these times</legend>
              {draft.blocked_windows.length > 0 ? (
                <ul className="mb-2 divide-y divide-border border-y border-border text-sm">
                  {draft.blocked_windows.map((bw, idx) => (
                    <li key={`${bw.day ?? "all"}-${bw.start_time}-${idx}`} className="flex items-center justify-between gap-2 py-1">
                      <span className="text-aura-navy-soft">
                        <span className="font-medium text-foreground">{bw.day ?? "Every day"}, {bw.start_time} to {bw.end_time}</span>
                        {bw.reason ? ` ${bw.reason}` : ""}
                      </span>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${bw.day ?? "every day"} ${bw.start_time}`}
                        onClick={() => setDraft((p) => ({ ...p, blocked_windows: p.blocked_windows.filter((_, i) => i !== idx) }))}
                      >
                        <X aria-hidden="true" />
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : null}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <select aria-label="Blocked day" value={blockDay} onChange={(e) => setBlockDay(e.target.value)} className={`${inputClass} max-sm:col-span-2`}>
                  <option value="">Every day</option>
                  {WEEKDAYS.map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
                <input aria-label="Blocked start time" type="time" value={blockStart} onChange={(e) => setBlockStart(e.target.value)} className={inputClass} />
                <input aria-label="Blocked end time" type="time" value={blockEnd} onChange={(e) => setBlockEnd(e.target.value)} className={inputClass} />
                <div className="flex gap-2 max-sm:col-span-2 sm:col-span-4 sm:row-start-2">
                  <input
                    type="text"
                    value={blockReason}
                    onChange={(e) => setBlockReason(e.target.value)}
                    placeholder="Reason (optional)"
                    aria-label="Blocked window reason"
                    className={inputClass}
                  />
                  <Button variant="outline" onClick={addBlockedWindow} className="h-auto"><Plus aria-hidden="true" /> Add</Button>
                </div>
              </div>
            </fieldset>

            {draft.learned_overrides && draft.learned_overrides.length > 0 ? (
              <div className="rounded-xl bg-accent p-4 text-sm">
                <div className="flex items-center justify-between gap-2">
                  <p className="font-semibold text-accent-foreground">AURA noticed your habits</p>
                  <Button variant="ghost" size="sm" disabled={saving} onClick={() => void resetLearnedPreferences()}>Forget them</Button>
                </div>
                <ul className="mt-1 space-y-2 text-aura-navy-soft">
                  {draft.learned_overrides.map((item) => (
                    <li key={item.field} className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        {item.message ??
                          `${humanize(item.field)}: ${String(item.suggested_value)}, seen ${item.observation_count} times`}
                      </span>
                      <Button variant="outline" size="sm" disabled={saving} onClick={() => void savePreferences({ [item.field]: item.suggested_value })}>
                        Use this
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>

          <div className="mt-5">
            <Button type="submit" disabled={saving}>
              {saving ? <Loader2 className="animate-spin" /> : null} Save study times
            </Button>
          </div>
        </form>

        <div className="lg:col-span-5">
          <AutomationPolicySelector
            policy={policy}
            saving={saving}
            onSelectLevel={(level) => void updateAutomationPolicy(level, false)}
            onDisableAll={() => void disableAutomation()}
          />
        </div>
      </div>
    </div>
  )
}
