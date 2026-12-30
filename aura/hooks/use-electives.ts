"use client"

import { useCallback, useEffect, useRef, useState } from "react"

export interface ElectiveSlot {
  master_id: string
  day: string
  day_of_week: number
  start_time: string
  end_time: string
  faculty_name: string
  room: string
}

export interface ElectiveCourse {
  course_code: string
  course_name: string
  course_type: string
  selected: boolean
  slots: ElectiveSlot[]
}

interface ElectivesResponse {
  cohort: { year: number; sem: number; sec: string }
  electives_configured: boolean
  electives: ElectiveCourse[]
}

export function useElectives({ enabled = true } = {}) {
  const [data, setData] = useState<ElectivesResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const pending = useRef<AbortController | null>(null)
  const refetch = useCallback(async () => {
    if (!enabled) return
    pending.current?.abort()
    const controller = new AbortController()
    pending.current = controller
    const { signal } = controller
    setLoading(true)
    setError(null)
    try {
      const res = await fetch("/api/timetable/electives", {
        cache: "no-store",
        signal,
      })
      const json = await res.json()
      if (!res.ok) {
        throw new Error(json?.detail || json?.error || "Failed to load electives")
      }
      if (!signal.aborted) setData(json)
    } catch (err) {
      if (signal.aborted) return
      setError(err instanceof Error ? err.message : "Failed to load electives")
    } finally {
      if (pending.current === controller) {
        pending.current = null
        setLoading(false)
      }
    }
  }, [enabled])

  const saveSelections = useCallback(async (courseCodes: string[]) => {
    setSaving(true)
    setError(null)
    try {
      const res = await fetch("/api/timetable/electives", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ course_codes: courseCodes }),
      })
      const json = await res.json()
      if (!res.ok) {
        throw new Error(json?.detail || json?.error || "Failed to save selections")
      }
      await refetch()
      return json
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save selections"
      setError(msg)
      throw err
    } finally {
      setSaving(false)
    }
  }, [refetch])

  useEffect(() => {
    if (!enabled) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refetch()
    return () => {
      pending.current?.abort()
      pending.current = null
    }
  }, [enabled, refetch])

  return { data: enabled ? data : null, loading: enabled && loading, error: enabled ? error : null, saving, refetch, saveSelections }
}
