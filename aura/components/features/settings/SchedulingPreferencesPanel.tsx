"use client"

import { useState } from "react"
import {
  AlertTriangle,
  Loader2,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
} from "lucide-react"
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
      <div className="mt-6 flex items-center justify-center rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-8">
        <Loader2 className="size-5 animate-spin text-theme-yellow" />
        <span className="ml-2.5 text-sm text-neutral-400">Loading scheduling preferences…</span>
      </div>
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
    <label className="block text-xs">
      <span className="mb-1 block font-semibold text-neutral-300">{label}</span>
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={val}
        onChange={(e) => onChange(Number(e.target.value) || min)}
        className="w-full rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs text-neutral-100 focus:border-theme-yellow/50 focus:outline-none"
      />
    </label>
  )

  return (
    <div className="mt-6 space-y-6">
      {error ? (
        <div role="alert" className="flex items-start justify-between gap-2 rounded-xl border border-theme-red/30 bg-theme-red/10 p-3.5 text-xs text-red-400">
          <div className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button type="button" onClick={() => void refetch()} className="shrink-0 font-semibold underline underline-offset-2 hover:text-white">
            Retry
          </button>
        </div>
      ) : null}

      <form onSubmit={handleSave} className="rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-6 shadow-2xl backdrop-blur-xl">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-neutral-100">
              <SlidersHorizontal className="size-4 text-theme-yellow" />
              Scheduling Preferences
              {refreshing ? <Loader2 className="size-3.5 animate-spin text-neutral-400" /> : null}
            </h2>
            <p className="mt-1 text-xs text-neutral-400">
              Deterministic rules used when AURA recommends study slots. Can be overridden per chat request.
            </p>
          </div>
          <button
            type="button"
            disabled={saving}
            onClick={handleResetDefaults}
            className="inline-flex items-center gap-1.5 rounded-xl border border-theme-gray-light bg-theme-black/30 px-3 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:text-white disabled:opacity-50"
          >
            <RotateCcw className="size-3.5" /> Reset to Defaults
          </button>
        </div>

        <div className="mb-5">
          <span className="mb-2 block text-xs font-semibold text-neutral-300">Preferred Study Days</span>
          <div className="flex flex-wrap gap-2">
            {WEEKDAYS.map((day) => {
              const active = draft.preferred_days.includes(day)
              return (
                <button
                  key={day}
                  type="button"
                  aria-pressed={active}
                  onClick={() => toggleDay(day)}
                  className={cn(
                    "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                    active
                      ? "border-theme-yellow/40 bg-theme-yellow/15 text-theme-yellow"
                      : "border-theme-gray-light bg-theme-black/30 text-neutral-400 hover:text-neutral-200",
                  )}
                >
                  {day.slice(0, 3)}
                </button>
              )
            })}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="block text-xs">
            <span className="mb-1 block font-semibold text-neutral-300">Preferred Study Start</span>
            <input type="time" value={primaryWindow.start_time} onChange={(e) => updatePrimaryWindow("start_time", e.target.value)} className="w-full rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs text-neutral-100 focus:border-theme-yellow/50 focus:outline-none" />
          </label>
          <label className="block text-xs">
            <span className="mb-1 block font-semibold text-neutral-300">Preferred Study End</span>
            <input type="time" value={primaryWindow.end_time} onChange={(e) => updatePrimaryWindow("end_time", e.target.value)} className="w-full rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs text-neutral-100 focus:border-theme-yellow/50 focus:outline-none" />
          </label>
          <label className="block text-xs">
            <span className="mb-1 block font-semibold text-neutral-300">Time-of-Day Preference</span>
            <select
              value={draft.morning_evening_bias}
              onChange={(e) => setDraft((p) => ({ ...p, morning_evening_bias: e.target.value as SchedulingPreferences["morning_evening_bias"] }))}
              className="w-full rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2 text-xs text-neutral-100 focus:border-theme-yellow/50 focus:outline-none"
            >
              <option value="morning">Morning</option>
              <option value="afternoon">Afternoon</option>
              <option value="evening">Evening</option>
              <option value="neutral">No preference</option>
            </select>
          </label>
          {numField("Preferred Session Length (min)", draft.preferred_session_minutes, 15, 240, 15, (n) => setDraft((p) => ({ ...p, preferred_session_minutes: n })))}
          {numField("Max Daily Study (min)", draft.max_daily_study_minutes, 30, 720, 30, (n) => setDraft((p) => ({ ...p, max_daily_study_minutes: n })))}
          {numField("Max Sessions / Day", draft.max_sessions_per_day, 1, 8, 1, (n) => setDraft((p) => ({ ...p, max_sessions_per_day: n })))}
          {numField("Min Break Between Sessions (min)", draft.min_break_minutes, 0, 120, 5, (n) => setDraft((p) => ({ ...p, min_break_minutes: n })))}
          {numField("Buffer Around Lectures (min)", draft.lecture_buffer_minutes, 0, 90, 5, (n) => setDraft((p) => ({ ...p, lecture_buffer_minutes: n })))}
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-theme-gray-light bg-theme-black/30 p-3">
          <label className="flex items-center gap-2 text-xs font-medium text-neutral-200">
            <input type="checkbox" checked={draft.avoid_late_night} onChange={(e) => setDraft((p) => ({ ...p, avoid_late_night: e.target.checked }))} className="size-4 accent-theme-yellow" />
            Avoid late-night scheduling
          </label>
          {draft.avoid_late_night ? (
            <label className="flex items-center gap-2 text-xs text-neutral-400">
              <span>Cutoff hour</span>
              <input type="number" min={18} max={23} value={draft.late_night_cutoff_hour} onChange={(e) => setDraft((p) => ({ ...p, late_night_cutoff_hour: Number(e.target.value) || 22 }))} className="w-16 rounded-lg border border-theme-gray-light bg-theme-black/40 px-2 py-1 text-xs text-neutral-100" />
            </label>
          ) : null}
        </div>

        <div className="mt-4 rounded-xl border border-theme-gray-light bg-theme-black/30 p-3">
          <span className="mb-2 block text-xs font-semibold text-neutral-300">Restricted / Blocked Windows</span>
          <div className="flex flex-wrap items-center gap-2">
            <select aria-label="Blocked day" value={blockDay} onChange={(e) => setBlockDay(e.target.value)} className="rounded-lg border border-theme-gray-light bg-theme-black/40 px-2.5 py-1.5 text-xs text-neutral-100">
              <option value="">Every day</option>
              {WEEKDAYS.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
            <input aria-label="Blocked start time" type="time" value={blockStart} onChange={(e) => setBlockStart(e.target.value)} className="rounded-lg border border-theme-gray-light bg-theme-black/40 px-2 py-1.5 text-xs text-neutral-100" />
            <input aria-label="Blocked end time" type="time" value={blockEnd} onChange={(e) => setBlockEnd(e.target.value)} className="rounded-lg border border-theme-gray-light bg-theme-black/40 px-2 py-1.5 text-xs text-neutral-100" />
            <input type="text" value={blockReason} onChange={(e) => setBlockReason(e.target.value)} placeholder="Reason (optional)" aria-label="Blocked window reason" className="min-w-[140px] flex-1 rounded-lg border border-theme-gray-light bg-theme-black/40 px-2.5 py-1.5 text-xs text-neutral-100 placeholder:text-neutral-500" />
            <button type="button" onClick={addBlockedWindow} className="inline-flex items-center gap-1 rounded-lg border border-theme-gray-light px-2.5 py-1.5 text-xs text-neutral-200 hover:bg-theme-gray-light">
              <Plus className="size-3.5" /> Add
            </button>
          </div>
          {draft.blocked_windows.length > 0 ? (
            <ul className="mt-2.5 space-y-1.5">
              {draft.blocked_windows.map((bw, idx) => (
                <li key={`${bw.day ?? "all"}-${bw.start_time}-${idx}`} className="flex items-center justify-between rounded-lg bg-theme-black/40 px-2.5 py-1.5 text-xs text-neutral-300">
                  <span>{bw.day ?? "Daily"} · {bw.start_time}–{bw.end_time}{bw.reason ? ` (${bw.reason})` : ""}</span>
                  <button type="button" aria-label="Remove restriction" onClick={() => setDraft((p) => ({ ...p, blocked_windows: p.blocked_windows.filter((_, i) => i !== idx) }))} className="text-neutral-500 hover:text-theme-red">
                    <Trash2 className="size-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>

        {draft.learned_overrides && draft.learned_overrides.length > 0 ? (
          <div className="mt-4 rounded-xl border border-theme-yellow/25 bg-theme-yellow/5 p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-theme-yellow">
                <Sparkles className="size-3.5" /> Learned Preference Suggestions
              </span>
              <button type="button" disabled={saving} onClick={() => void resetLearnedPreferences()} className="text-[11px] font-medium text-neutral-400 underline underline-offset-2 hover:text-neutral-200">
                Reset Learned
              </button>
            </div>
            <ul className="mt-2 space-y-1.5 text-xs text-neutral-300">
              {draft.learned_overrides.map((item) => (
                <li key={item.field} className="flex flex-wrap items-center justify-between gap-2">
                  <span>{item.message ?? `${item.field}: ${String(item.suggested_value)} (observed ${item.observation_count}x)`}</span>
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void savePreferences({ [item.field]: item.suggested_value })}
                    className="rounded-lg border border-theme-yellow/40 bg-theme-yellow/10 px-2.5 py-0.5 text-[11px] font-semibold text-theme-yellow hover:bg-theme-yellow/20 disabled:opacity-50"
                  >
                    Accept
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        <button type="submit" disabled={saving} className="mt-5 flex w-full items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-theme-red to-theme-yellow py-2.5 text-sm font-bold text-black transition-opacity hover:opacity-90 disabled:opacity-60">
          {saving ? <Loader2 className="size-4 animate-spin" /> : null}
          Save Scheduling Preferences
        </button>
      </form>

      <AutomationPolicySelector
        policy={policy}
        saving={saving}
        onSelectLevel={(level) => void updateAutomationPolicy(level, false)}
        onDisableAll={() => void disableAutomation()}
      />
    </div>
  )
}
