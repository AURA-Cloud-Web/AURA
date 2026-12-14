"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type {
  AutomationLevel,
  AutomationPolicy,
  SchedulingPreferences,
} from "@/lib/chat-types"
import { toastError, toastSuccess } from "@/lib/toast"

const DEFAULT_PREFERENCES: SchedulingPreferences = {
  preferred_days: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
  preferred_windows: [{ start_time: "18:00", end_time: "21:00", label: "Evening study" }],
  morning_evening_bias: "evening",
  min_break_minutes: 15,
  max_daily_study_minutes: 240,
  preferred_session_minutes: 60,
  max_sessions_per_day: 3,
  avoid_late_night: true,
  late_night_cutoff_hour: 22,
  lecture_buffer_minutes: 15,
  exam_priority_weight: 1.5,
  blocked_windows: [],
  learned_overrides: [],
}

const DEFAULT_POLICY: AutomationPolicy = {
  automation_level: 0,
  automation_disabled: false,
  advanced_automation_allowed: false,
}

async function readErrorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const data = (await res.json()) as { error?: string; detail?: string }
    if (typeof data?.error === "string" && data.error) return data.error
    if (typeof data?.detail === "string" && data.detail) return data.detail
  } catch {
    // ignore non-JSON body
  }
  return fallback
}

export function useSchedulingPreferences({ enabled = true } = {}) {
  const [preferences, setPreferences] = useState<SchedulingPreferences>(DEFAULT_PREFERENCES)
  const [policy, setPolicy] = useState<AutomationPolicy>(DEFAULT_POLICY)
  const [loading, setLoading] = useState(enabled)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const controllerRef = useRef<AbortController | null>(null)

  const refetch = useCallback(async () => {
    if (!enabled) return
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setLoading(true)
    setError(null)
    try {
      const [prefRes, policyRes] = await Promise.all([
        fetch("/api/calendar/scheduling-preferences", { cache: "no-store", signal: controller.signal }),
        fetch("/api/calendar/automation-policy", { cache: "no-store", signal: controller.signal }),
      ])
      if (!prefRes.ok) {
        throw new Error(await readErrorMessage(prefRes, "Failed to load scheduling preferences."))
      }
      const prefData = (await prefRes.json()) as Partial<SchedulingPreferences>
      setPreferences({ ...DEFAULT_PREFERENCES, ...prefData })

      if (policyRes.ok) {
        const policyData = (await policyRes.json()) as Partial<AutomationPolicy>
        setPolicy({ ...DEFAULT_POLICY, ...policyData })
      }
      setHasLoadedOnce(true)
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return
      setError(err instanceof Error ? err.message : "Failed to load scheduling preferences.")
    } finally {
      if (controllerRef.current === controller) {
        setLoading(false)
      }
    }
  }, [enabled])

  useEffect(() => {
    if (!enabled) return
    let active = true
    queueMicrotask(() => {
      if (active) void refetch()
    })
    return () => {
      active = false
      controllerRef.current?.abort()
    }
  }, [enabled, refetch])

  const savePreferences = useCallback(async (patch: Partial<SchedulingPreferences>) => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/calendar/scheduling-preferences", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      })
      if (!res.ok) {
        const msg = await readErrorMessage(res, "Failed to save scheduling preferences.")
        throw new Error(msg)
      }
      const updated = (await res.json()) as Partial<SchedulingPreferences>
      setPreferences((prev) => ({ ...prev, ...patch, ...updated }))
      toastSuccess("Scheduling preferences saved")
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save scheduling preferences."
      setError(msg)
      toastError(msg)
      return false
    } finally {
      setSaving(false)
    }
  }, [])

  const resetPreferences = useCallback(async () => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/calendar/scheduling-preferences", { method: "DELETE" })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to reset scheduling preferences."))
      }
      const updated = (await res.json().catch(() => null)) as Partial<SchedulingPreferences> | null
      setPreferences({ ...DEFAULT_PREFERENCES, ...(updated ?? {}) })
      toastSuccess("Preferences reset to defaults")
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to reset scheduling preferences."
      setError(msg)
      toastError(msg)
      return false
    } finally {
      setSaving(false)
    }
  }, [])

  const resetLearnedPreferences = useCallback(async () => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/calendar/scheduling-preferences/reset-learned", {
        method: "POST",
      })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to clear learned preferences."))
      }
      setPreferences((prev) => ({ ...prev, learned_overrides: [] }))
      toastSuccess("Learned preference suggestions cleared")
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to clear learned preferences."
      setError(msg)
      toastError(msg)
      return false
    } finally {
      setSaving(false)
    }
  }, [])

  const updateAutomationPolicy = useCallback(
    async (level: AutomationLevel, disabled = false) => {
      setSaving(true)
      setError(null)
      try {
        const res = await fetch("/api/calendar/automation-policy", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            automation_level: level,
            automation_disabled: disabled,
          }),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to update automation policy."))
        }
        const updated = (await res.json()) as Partial<AutomationPolicy>
        setPolicy((prev) => ({
          ...prev,
          automation_level: level,
          automation_disabled: disabled,
          ...updated,
        }))
        if (typeof window !== "undefined") {
          window.dispatchEvent(new Event("aura:calendar-goals-changed"))
        }
        toastSuccess("Automation policy updated")
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to update automation policy."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setSaving(false)
      }
    },
    [],
  )

  const disableAutomation = useCallback(async () => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/calendar/automation-policy/disable", {
        method: "POST",
      })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to disable automation."))
      }
      const updated = (await res.json().catch(() => null)) as Partial<AutomationPolicy> | null
      setPolicy((prev) => ({
        ...prev,
        automation_level: 0,
        automation_disabled: true,
        ...(updated ?? {}),
      }))
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("aura:calendar-goals-changed"))
      }
      toastSuccess("Proactive automation disabled")
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to disable automation."
      setError(msg)
      toastError(msg)
      return false
    } finally {
      setSaving(false)
    }
  }, [])

  return {
    preferences,
    policy,
    loading: enabled && loading,
    hasLoadedOnce,
    refreshing: enabled && loading && hasLoadedOnce,
    saving,
    error,
    refetch,
    savePreferences,
    resetPreferences,
    resetLearnedPreferences,
    updateAutomationPolicy,
    disableAutomation,
  }
}
