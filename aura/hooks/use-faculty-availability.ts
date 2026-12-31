"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type {
  AvailabilityRuleType,
  BookingPolicy,
  FacultyAvailabilityRule,
} from "@/lib/chat-types"
import { toastError, toastSuccess, toastUndo } from "@/lib/toast"

export interface SaveAvailabilityRuleInput {
  rule_id?: string
  rule_type: AvailabilityRuleType
  day_of_week?: number | null
  day?: string | null
  date?: string | null
  start_time: string
  end_time: string
  slot_duration_minutes?: number
  buffer_minutes?: number
  location?: string | null
  meeting_link?: string | null
  label?: string | null
  is_active?: boolean
}

const DEFAULT_POLICY: BookingPolicy = {
  min_notice_minutes: 60,
  max_horizon_days: 14,
  min_duration_minutes: 15,
  max_duration_minutes: 90,
  default_duration_minutes: 30,
  buffer_minutes: 10,
  cancellation_deadline_minutes: 60,
  auto_confirm_office_hours: false,
  working_hours_start: "09:00",
  working_hours_end: "18:00",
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

export function useFacultyAvailability({ enabled = true } = {}) {
  const [rules, setRules] = useState<FacultyAvailabilityRule[]>([])
  const [policy, setPolicy] = useState<BookingPolicy>(DEFAULT_POLICY)
  const [loading, setLoading] = useState(enabled)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [saving, setSaving] = useState(false)
  const [busyRuleId, setBusyRuleId] = useState<string | null>(null)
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
      const [rulesRes, policyRes] = await Promise.all([
        fetch("/api/calendar/availability/rules", { cache: "no-store", signal: controller.signal }),
        fetch("/api/calendar/policies", { cache: "no-store", signal: controller.signal }),
      ])
      if (!rulesRes.ok) {
        throw new Error(await readErrorMessage(rulesRes, "Failed to load availability rules."))
      }
      const rulesData = (await rulesRes.json()) as
        | FacultyAvailabilityRule[]
        | { rules?: FacultyAvailabilityRule[] }
      setRules(Array.isArray(rulesData) ? rulesData : (rulesData.rules ?? []))

      if (!policyRes.ok) throw new Error("Could not load booking rules.")
      {
        const policyData = (await policyRes.json()) as Partial<BookingPolicy> & {
          policy?: Partial<BookingPolicy>
        }
        const resolved = policyData.policy ?? policyData
        setPolicy({ ...DEFAULT_POLICY, ...resolved })
      }
      setHasLoadedOnce(true)
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return
      setError(err instanceof Error ? err.message : "Failed to load faculty availability.")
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

  const saveRule = useCallback(
    async (input: SaveAvailabilityRuleInput) => {
      setSaving(true)
      setError(null)
      try {
        const res = await fetch("/api/calendar/availability/rules", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(input),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to save availability rule."))
        }
        toastSuccess("Availability rule saved")
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to save availability rule."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setSaving(false)
      }
    },
    [refetch],
  )

  const deleteRule = useCallback(
    async (rule: FacultyAvailabilityRule) => {
      const ruleId = rule.rule_id
      setBusyRuleId(ruleId)
      setError(null)
      try {
        const res = await fetch(`/api/calendar/availability/rules/${encodeURIComponent(ruleId)}`, {
          method: "DELETE",
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to delete availability rule."))
        }
        // saveRule says what happened itself, failures included.
        toastUndo("Availability rule removed", async () => { await saveRule({ ...rule, rule_id: undefined }) })
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to delete availability rule."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyRuleId(null)
      }
    },
    [refetch, saveRule],
  )

  const savePolicy = useCallback(async (patch: Partial<BookingPolicy>) => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/calendar/policies", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to save booking policy."))
      }
      const updated = (await res.json()) as Partial<BookingPolicy> & {
        policy?: Partial<BookingPolicy>
      }
      const resolved = updated.policy ?? updated
      setPolicy((prev) => ({ ...prev, ...patch, ...resolved }))
      toastSuccess("Booking policy updated")
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save booking policy."
      setError(msg)
      toastError(msg)
      return false
    } finally {
      setSaving(false)
    }
  }, [])

  return {
    rules,
    policy,
    loading: enabled && loading,
    hasLoadedOnce,
    refreshing: enabled && loading && hasLoadedOnce,
    saving,
    busyRuleId,
    error,
    refetch,
    saveRule,
    deleteRule,
    savePolicy,
  }
}
