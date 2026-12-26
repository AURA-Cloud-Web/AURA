"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type {
  SharedEventRecord,
  SharedEventRSVPStatus,
  SharedEventVisibility,
} from "@/lib/chat-types"
import { toastError, toastSuccess } from "@/lib/toast"

export interface CreateSharedEventInput {
  title: string
  description?: string
  category: string
  visibility: SharedEventVisibility
  department?: string
  start_at: string
  end_at: string
  location?: string
  meeting_link?: string
  max_participants?: number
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

export function useSharedEvents({ enabled = true } = {}) {
  const [events, setEvents] = useState<SharedEventRecord[]>([])
  const [canCreate, setCanCreate] = useState(false)
  const [loading, setLoading] = useState(enabled)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [busyEventId, setBusyEventId] = useState<string | null>(null)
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
      const res = await fetch("/api/calendar/shared-events", {
        cache: "no-store",
        signal: controller.signal,
      })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to load shared university events."))
      }
      const raw = (await res.json()) as
        | SharedEventRecord[]
        | { events?: SharedEventRecord[]; can_create?: boolean }
      if (Array.isArray(raw)) {
        setEvents(raw)
      } else {
        setEvents(raw.events ?? [])
        setCanCreate(Boolean(raw.can_create))
      }
      setHasLoadedOnce(true)
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return
      setError(err instanceof Error ? err.message : "Failed to load shared university events.")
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

    const onRefresh = () => {
      void refetch()
    }
    window.addEventListener("aura:timetable-changed", onRefresh)
    window.addEventListener("aura:calendar-bookings-changed", onRefresh)

    return () => {
      active = false
      controllerRef.current?.abort()
      window.removeEventListener("aura:timetable-changed", onRefresh)
      window.removeEventListener("aura:calendar-bookings-changed", onRefresh)
    }
  }, [enabled, refetch])

  const createEvent = useCallback(
    async (input: CreateSharedEventInput): Promise<boolean> => {
      setSubmitting(true)
      setError(null)
      try {
        const res = await fetch("/api/calendar/shared-events", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(input),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to create shared event."))
        }
        toastSuccess("Shared event created")
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to create shared event."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setSubmitting(false)
      }
    },
    [refetch],
  )

  const rsvpEvent = useCallback(
    async (eventId: string, status: SharedEventRSVPStatus, syncToCalendar = true): Promise<boolean> => {
      setBusyEventId(eventId)
      setError(null)
      // Show the choice at once, and put the old one back if it is not saved.
      const before = events.find((e) => e.event_id === eventId)?.my_rsvp
      const showRsvp = (my_rsvp: SharedEventRecord["my_rsvp"]) =>
        setEvents((prev) => prev.map((e) => (e.event_id === eventId ? { ...e, my_rsvp } : e)))
      showRsvp(status)
      try {
        const res = await fetch(`/api/calendar/shared-events/${encodeURIComponent(eventId)}/rsvp`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status, sync_to_calendar: syncToCalendar }),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to update RSVP."))
        }
        toastSuccess(`RSVP updated: ${status}`)
        await refetch()
        return true
      } catch (err) {
        showRsvp(before)
        const msg = err instanceof Error ? err.message : "Failed to update RSVP."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyEventId(null)
      }
    },
    [events, refetch],
  )

  const cancelEvent = useCallback(
    async (eventId: string): Promise<boolean> => {
      setBusyEventId(eventId)
      setError(null)
      try {
        const res = await fetch(`/api/calendar/shared-events/${encodeURIComponent(eventId)}`, {
          method: "DELETE",
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to cancel shared event."))
        }
        toastSuccess("Shared event cancelled")
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to cancel shared event."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyEventId(null)
      }
    },
    [refetch],
  )

  return {
    events,
    canCreate,
    loading: enabled && loading,
    hasLoadedOnce,
    refreshing: enabled && loading && hasLoadedOnce,
    submitting,
    busyEventId,
    error,
    refetch,
    createEvent,
    rsvpEvent,
    cancelEvent,
  }
}
