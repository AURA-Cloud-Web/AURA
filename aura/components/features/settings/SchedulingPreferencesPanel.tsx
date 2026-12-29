"use client"

import { useState } from "react"
import {
  AlertTriangle,
  Check,
  Clock,
  Loader2,
  Moon,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
} from "lucide-react"
import { MoreOptions } from "@/components/ui/more-options"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { cn } from "@/lib/utils"
import { useSchedulingPreferences } from "@/hooks/use-scheduling-preferences"
import type { SchedulingPreferences } from "@/lib/chat-types"
import { AutomationPolicySelector } from "./AutomationPolicySelector"

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const

export function SchedulingPreferencesPanel({ enabled = true }: { enabled?: boolean }) {
  const {
    preferences,
    policy,
    loading,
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

  if (loading && !hasLoadedOnce) {
    return (
      <CardsSkeleton label="Loading scheduling preferences…" count={2} cardClassName="h-64" />
    )
  }

  const numField = (
    label: string,
    unit: string,
    val: number,
    min: number,
    max: number,
    step: number,
    onChange: (n: number) => void,
  ) => (
    <label className="block">
      <span className="mb-1 block truncate text-[11px] font-semibold text-aura-navy-soft">{label}</span>
      <div className="relative">
        <input
          type="number"
          min={min}
          max={max}
          step={step}
          value={val}
          onChange={(e) => onChange(Number(e.target.value) || min)}
          className="w-full rounded-xl border border-border bg-aura-surface-subtle py-1.5 pl-2.5 pr-9 text-xs font-medium text-aura-navy transition-colors focus:border-aura-cobalt focus:bg-card focus:outline-none focus:ring-2 focus:ring-blue-500/15"
        />
        <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 text-[10px] font-medium text-quiet">
          {unit}
        </span>
      </div>
    </label>
  )

  return (
    <div className="space-y-4">
      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-destructive">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2">
            Retry
          </button>
        </div>
      ) : null}

      {/* Single-Viewport Two-Column Desktop Workspace */}
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-12">
        {/* Left Column: Study Preferences Form */}
        <form
          onSubmit={handleSave}
          className="rounded-2xl border border-border bg-card p-4 shadow-[0_1px_3px_rgba(23,37,84,0.04)] sm:p-5 lg:col-span-7"
        >
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-subtle-line pb-3.5">
            <div className="flex items-center gap-2.5">
              <span className="inline-flex size-8 shrink-0 items-center justify-center rounded-xl bg-accent text-aura-cobalt ring-1 ring-blue-100">
                <SlidersHorizontal className="size-4" />
              </span>
              <div>
                <h2 className="flex items-center gap-2 text-sm font-bold text-aura-navy">
                  Scheduling Preferences
                  {refreshing ? <Loader2 className="size-3.5 animate-spin text-quiet" /> : null}
                </h2>
                <p className="text-[11px] text-quiet">
                  Default study rules used when AURA plans sessions.
                </p>
              </div>
            </div>
            <button
              type="button"
              disabled={saving}
              onClick={handleResetDefaults}
              className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-[11px] font-semibold text-aura-slate transition-colors hover:border-hover-line hover:bg-card hover:text-aura-navy disabled:opacity-50"
            >
              <RotateCcw className="size-3" /> Reset to Defaults
            </button>
          </div>

          <div className="space-y-4">
            {/* Row 1: Study Days & Time-of-Day Bias */}
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
              <div className="min-w-0 flex-1">
                <span className="mb-1.5 block text-[11px] font-semibold text-aura-navy-soft">
                  Preferred Study Days
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {WEEKDAYS.map((day) => {
                    const active = draft.preferred_days.includes(day)
                    return (
                      <button
                        key={day}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleDay(day)}
                        className={cn(
                          "rounded-lg border px-2.5 py-1 text-xs font-semibold transition-all",
                          active
                            ? "border-aura-cobalt bg-accent text-aura-cobalt-hover"
                            : "border-border bg-aura-surface-subtle text-quiet hover:border-input hover:text-aura-navy",
                        )}
                      >
                        {day.slice(0, 3)}
                      </button>
                    )
                  })}
                </div>
              </div>

              <label className="block sm:w-40">
                <span className="mb-1.5 block text-[11px] font-semibold text-aura-navy-soft">
                  Time-of-Day
                </span>
                <select
                  value={draft.morning_evening_bias}
                  onChange={(e) =>
                    setDraft((p) => ({
                      ...p,
                      morning_evening_bias: e.target.value as SchedulingPreferences["morning_evening_bias"],
                    }))
                  }
                  className="w-full rounded-xl border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-xs font-medium text-aura-navy focus:border-aura-cobalt focus:bg-card focus:outline-none"
                >
                  <option value="morning">Morning</option>
                  <option value="afternoon">Afternoon</option>
                  <option value="evening">Evening</option>
                  <option value="neutral">No preference</option>
                </select>
              </label>
            </div>

            {/* Row 2: Preferred Study Window + Late-Night Guard */}
            <div className="grid grid-cols-1 gap-3 rounded-xl border border-border bg-aura-surface-subtle p-3 sm:grid-cols-12 sm:items-end">
              <label className="block sm:col-span-3">
                <span className="mb-1 flex items-center gap-1 text-[11px] font-semibold text-aura-navy-soft">
                  <Clock className="size-3 text-aura-cobalt" /> Study Start
                </span>
                <input
                  type="time"
                  value={primaryWindow.start_time}
                  onChange={(e) => updatePrimaryWindow("start_time", e.target.value)}
                  className="w-full rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-aura-navy focus:border-aura-cobalt focus:outline-none"
                />
              </label>
              <label className="block sm:col-span-3">
                <span className="mb-1 block text-[11px] font-semibold text-aura-navy-soft">Study End</span>
                <input
                  type="time"
                  value={primaryWindow.end_time}
                  onChange={(e) => updatePrimaryWindow("end_time", e.target.value)}
                  className="w-full rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-aura-navy focus:border-aura-cobalt focus:outline-none"
                />
              </label>
              <div className="flex items-center justify-between gap-2 rounded-lg border border-border bg-card px-3 py-1.5 sm:col-span-6">
                <label className="flex cursor-pointer items-center gap-2 text-xs font-medium text-aura-navy-soft">
                  <input
                    type="checkbox"
                    checked={draft.avoid_late_night}
                    onChange={(e) => setDraft((p) => ({ ...p, avoid_late_night: e.target.checked }))}
                    className="size-3.5 rounded accent-aura-cobalt"
                  />
                  <Moon className="size-3.5 text-quiet" />
                  <span>Avoid late night</span>
                </label>
                {draft.avoid_late_night ? (
                  <label className="flex items-center gap-1.5 text-[11px] text-quiet">
                    <span>After</span>
                    <input
                      type="number"
                      min={18}
                      max={23}
                      value={draft.late_night_cutoff_hour}
                      onChange={(e) =>
                        setDraft((p) => ({ ...p, late_night_cutoff_hour: Number(e.target.value) || 22 }))
                      }
                      className="w-12 rounded-md border border-border bg-aura-surface-subtle px-1.5 py-0.5 text-center text-xs font-semibold text-aura-navy"
                    />
                    <span>h</span>
                  </label>
                ) : null}
              </div>
            </div>

            {/* Row 3: 5-Column Session Limits */}
            <MoreOptions label="Session limits" hint="Length, breaks and how many a day">
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
              {numField("Session", "min", draft.preferred_session_minutes, 15, 240, 15, (n) =>
                setDraft((p) => ({ ...p, preferred_session_minutes: n })),
              )}
              {numField("Daily Cap", "min", draft.max_daily_study_minutes, 30, 720, 30, (n) =>
                setDraft((p) => ({ ...p, max_daily_study_minutes: n })),
              )}
              {numField("Max / Day", "max", draft.max_sessions_per_day, 1, 8, 1, (n) =>
                setDraft((p) => ({ ...p, max_sessions_per_day: n })),
              )}
              {numField("Min Break", "min", draft.min_break_minutes, 0, 120, 5, (n) =>
                setDraft((p) => ({ ...p, min_break_minutes: n })),
              )}
              {numField("Class Buffer", "min", draft.lecture_buffer_minutes, 0, 90, 5, (n) =>
                setDraft((p) => ({ ...p, lecture_buffer_minutes: n })),
              )}
            </div>
            </MoreOptions>

            {/* Row 4: Restricted / Blocked Windows */}
            <div className="rounded-xl border border-border bg-aura-surface-subtle p-3">
              <span className="mb-2 block text-[11px] font-semibold text-aura-navy-soft">
                Restricted / Blocked Windows
              </span>
              <div className="flex flex-wrap items-center gap-1.5">
                <select
                  aria-label="Blocked day"
                  value={blockDay}
                  onChange={(e) => setBlockDay(e.target.value)}
                  className="rounded-lg border border-border bg-card px-2 py-1.5 text-xs text-aura-navy"
                >
                  <option value="">Every day</option>
                  {WEEKDAYS.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
                <input
                  aria-label="Blocked start time"
                  type="time"
                  value={blockStart}
                  onChange={(e) => setBlockStart(e.target.value)}
                  className="rounded-lg border border-border bg-card px-2 py-1.5 text-xs text-aura-navy"
                />
                <input
                  aria-label="Blocked end time"
                  type="time"
                  value={blockEnd}
                  onChange={(e) => setBlockEnd(e.target.value)}
                  className="rounded-lg border border-border bg-card px-2 py-1.5 text-xs text-aura-navy"
                />
                <input
                  type="text"
                  value={blockReason}
                  onChange={(e) => setBlockReason(e.target.value)}
                  placeholder="Reason (optional)"
                  aria-label="Blocked window reason"
                  className="min-w-[120px] flex-1 rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs text-aura-navy placeholder:text-quiet"
                />
                <button
                  type="button"
                  onClick={addBlockedWindow}
                  className="inline-flex items-center gap-1 rounded-lg border border-input bg-card px-2.5 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-aura-cobalt hover:bg-accent hover:text-aura-cobalt-hover"
                >
                  <Plus className="size-3.5" /> Add
                </button>
              </div>
              {draft.blocked_windows.length > 0 ? (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {draft.blocked_windows.map((bw, idx) => (
                    <span
                      key={`${bw.day ?? "all"}-${bw.start_time}-${idx}`}
                      className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-1 text-[11px] font-medium text-aura-navy-soft"
                    >
                      <span>
                        {bw.day ?? "Daily"} · {bw.start_time}–{bw.end_time}
                        {bw.reason ? ` (${bw.reason})` : ""}
                      </span>
                      <button
                        type="button"
                        aria-label="Remove restriction"
                        onClick={() =>
                          setDraft((p) => ({
                            ...p,
                            blocked_windows: p.blocked_windows.filter((_, i) => i !== idx),
                          }))
                        }
                        className="text-quiet hover:text-destructive"
                      >
                        <Trash2 className="size-3" />
                      </button>
                    </span>
                  ))}
                </div>
              ) : null}
            </div>

            {draft.learned_overrides && draft.learned_overrides.length > 0 ? (
              <div className="rounded-xl border border-blue-200 bg-accent/60 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 text-xs font-semibold text-aura-cobalt-hover">
                    <Sparkles className="size-3.5 text-aura-cobalt" /> Learned Preference Suggestions
                  </span>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void resetLearnedPreferences()}
                    className="text-[11px] font-medium text-quiet underline underline-offset-2 hover:text-aura-navy"
                  >
                    Reset Learned
                  </button>
                </div>
                <ul className="mt-2 space-y-1.5 text-xs text-aura-navy-soft">
                  {draft.learned_overrides.map((item) => (
                    <li key={item.field} className="flex flex-wrap items-center justify-between gap-2">
                      <span>
                        {item.message ??
                          `${item.field}: ${String(item.suggested_value)} (observed ${item.observation_count}x)`}
                      </span>
                      <button
                        type="button"
                        disabled={saving}
                        onClick={() => void savePreferences({ [item.field]: item.suggested_value })}
                        className="rounded-lg border border-blue-300 bg-card px-2.5 py-0.5 text-[11px] font-semibold text-aura-cobalt hover:bg-accent disabled:opacity-50"
                      >
                        Accept
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>

          {/* Clean Footer Action Bar */}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-subtle-line pt-3.5">
            <span className="text-[11px] text-quiet">
              Can be overridden anytime inside chat.
            </span>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-primary hover:bg-action-hover px-4 py-2 text-xs font-semibold text-primary-foreground shadow-xs transition-all hover:brightness-105 disabled:opacity-60"
            >
              {saving ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
              Save Scheduling Preferences
            </button>
          </div>
        </form>

        {/* Right Column: Automation Policy */}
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
