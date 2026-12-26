"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type {
  AppointmentRecord,
  BookingType,
  UnifiedNotificationRecord,
} from "@/lib/chat-types"
import {
  fetchBookingAuditLog,
  fetchFacultyAvailabilitySlots,
  findCommonMeetingSlots,
  readApiErrorMessage,
  searchCalendarDirectory,
  type FindCommonSlotsInput,
} from "@/lib/api/calendar-bookings-client"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { toastError, toastSuccess } from "@/lib/toast"

export type BookingLifecycleAction = "confirm" | "reschedule" | "cancel"
export type { FindCommonSlotsInput }

export interface CreateBookingInput {
  booking_type: BookingType
  title: string
  description?: string
  host_erp_id?: string
  participant_erp_ids?: string[]
  optional_erp_ids?: string[]
  start_at: string
  end_at?: string
  duration_minutes?: number
  location?: string
  create_meet_link?: boolean
  idempotency_key?: string
}

const BOOKINGS_SSE_BACKOFF_MS = [3_000, 6_000, 15_000, 30_000]

export function useCalendarBookings({ enabled = true } = {}) {
  const [bookings, setBookings] = useState<AppointmentRecord[]>([])
  const [notifications, setNotifications] = useState<UnifiedNotificationRecord[]>([])
  const [loading, setLoading] = useState(enabled)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [busyBookingId, setBusyBookingId] = useState<string | null>(null)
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
      const [bookingsRes, notifsRes] = await Promise.all([
        fetch("/api/calendar/bookings", { cache: "no-store", signal: controller.signal }),
        fetch("/api/calendar/notifications?unread_only=true", {
          cache: "no-store",
          signal: controller.signal,
        }),
      ])
      if (!bookingsRes.ok) {
        throw new Error(await readApiErrorMessage(bookingsRes, "Failed to load appointments and meetings."))
      }
      const rawBookings = (await bookingsRes.json()) as
        | AppointmentRecord[]
        | { bookings?: AppointmentRecord[]; appointments?: AppointmentRecord[] }
      setBookings(
        Array.isArray(rawBookings)
          ? rawBookings
          : (rawBookings.bookings ?? rawBookings.appointments ?? []),
      )

      if (notifsRes.ok) {
        const rawNotifs = (await notifsRes.json()) as
          | UnifiedNotificationRecord[]
          | { notifications?: UnifiedNotificationRecord[] }
        setNotifications(Array.isArray(rawNotifs) ? rawNotifs : (rawNotifs.notifications ?? []))
      }
      setHasLoadedOnce(true)
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return
      setError(err instanceof Error ? err.message : "Failed to load appointments and meetings.")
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

    const onChanged = () => {
      void refetch()
    }
    window.addEventListener("aura:calendar-bookings-changed", onChanged)
    window.addEventListener("focus", onChanged)

    let eventSource: EventSource | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let reconnectAttempt = 0

    const isSnapshotEvent = (event?: Event): boolean => {
      if (!event || !("data" in event)) return false
      const raw = (event as MessageEvent).data
      if (typeof raw !== "string" || !raw) return false
      try {
        const parsed = JSON.parse(raw) as { snapshot?: boolean; type?: string }
        return Boolean(parsed?.snapshot) || parsed?.type === "calendar_snapshot"
      } catch {
        return false
      }
    }

    const connectSse = () => {
      if (!active || typeof EventSource === "undefined") return
      try {
        eventSource = new EventSource("/api/calendar/events")
        const refreshOnEvent = (event?: Event) => {
          if (!active || isSnapshotEvent(event)) return
          void refetch()
        }
        eventSource.onopen = () => {
          reconnectAttempt = 0
        }
        for (const name of [
          "booking_proposed",
          "booking_confirmed",
          "booking_rescheduled",
          "booking_cancelled",
          "notification_created",
        ]) {
          eventSource.addEventListener(name, refreshOnEvent)
        }
        eventSource.onmessage = refreshOnEvent
        eventSource.onerror = () => {
          eventSource?.close()
          eventSource = null
          if (!active) return
          const delayMs =
            BOOKINGS_SSE_BACKOFF_MS[Math.min(reconnectAttempt, BOOKINGS_SSE_BACKOFF_MS.length - 1)]
          reconnectAttempt += 1
          if (reconnectTimer) clearTimeout(reconnectTimer)
          reconnectTimer = setTimeout(() => {
            reconnectTimer = null
            connectSse()
          }, delayMs)
        }
      } catch {
        eventSource = null
      }
    }

    connectSse()

    return () => {
      active = false
      if (reconnectTimer) clearTimeout(reconnectTimer)
      controllerRef.current?.abort()
      window.removeEventListener("aura:calendar-bookings-changed", onChanged)
      window.removeEventListener("focus", onChanged)
      eventSource?.close()
    }
  }, [enabled, refetch])

  const createBooking = useCallback(
    async (input: CreateBookingInput): Promise<AppointmentRecord | null> => {
      setSubmitting(true)
      setError(null)
      try {
        const key = input.idempotency_key ?? idempotencyKey("booking", input)
        const res = await fetch("/api/calendar/bookings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            ...input,
            idempotency_key: key,
          }),
        })
        if (!res.ok) {
          throw new Error(await readApiErrorMessage(res, "Failed to submit booking request."))
        }
        const created = (await res.json()) as AppointmentRecord
        settleIdempotencyKey(key)
        toastSuccess("Booking request submitted")
        await refetch()
        return created
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to submit booking request."
        setError(msg)
        toastError(msg)
        return null
      } finally {
        setSubmitting(false)
      }
    },
    [refetch],
  )

  const runBookingAction = useCallback(
    async (
      bookingId: string,
      action: BookingLifecycleAction,
      payload?: {
        revision?: number
        reason?: string
        start_at?: string
        end_at?: string
        duration_minutes?: number
        location?: string
      },
    ): Promise<boolean> => {
      setBusyBookingId(bookingId)
      setError(null)
      try {
        const key = idempotencyKey(`booking/${bookingId}/${action}`, payload)
        const res = await fetch(`/api/calendar/bookings/${encodeURIComponent(bookingId)}/action`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
          body: JSON.stringify({
            action,
            ...payload,
          }),
        })
        if (!res.ok) {
          throw new Error(await readApiErrorMessage(res, `Failed to ${action} booking.`))
        }
        settleIdempotencyKey(key)
        const labels: Record<BookingLifecycleAction, string> = {
          confirm: "Booking confirmed",
          reschedule: "Booking rescheduled",
          cancel: "Booking cancelled",
        }
        toastSuccess(labels[action])
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : `Failed to ${action} booking.`
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyBookingId(null)
      }
    },
    [refetch],
  )

  const markNotificationRead = useCallback(
    async (notificationId: string) => {
      setNotifications((prev) => prev.filter((n) => n.notification_id !== notificationId))
      try {
        const res = await fetch(
          `/api/calendar/notifications/${encodeURIComponent(notificationId)}/read`,
          { method: "POST" },
        )
        if (!res.ok) {
          throw new Error(await readApiErrorMessage(res, "Failed to dismiss notification."))
        }
      } catch (err) {
        toastError(err instanceof Error ? err.message : "Failed to dismiss notification.")
        await refetch()
      }
    },
    [refetch],
  )

  return {
    bookings,
    notifications,
    loading: enabled && loading,
    hasLoadedOnce,
    refreshing: enabled && loading && hasLoadedOnce,
    submitting,
    busyBookingId,
    error,
    refetch,
    searchDirectory: searchCalendarDirectory,
    fetchFacultyAvailability: fetchFacultyAvailabilitySlots,
    findCommonSlots: findCommonMeetingSlots,
    createBooking,
    runBookingAction,
    markNotificationRead,
    fetchAuditLog: fetchBookingAuditLog,
  }
}
