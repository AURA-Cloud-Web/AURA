"use client"

import { useCallback, useEffect, useRef, useState } from "react"

export type CalendarSyncStatus = "loading" | "unavailable" | "not_connected" | "connected" | "syncing"
export type CalendarSyncPhase = "idle" | "queued" | "running" | "completed" | "failed"

interface SyncResult {
  created?: number
  updated?: number
  removed?: number
  errors?: string[]
}

interface SyncPollResult extends SyncResult {
  state: "idle" | "syncing" | "completed" | "failed"
  phase?: CalendarSyncPhase
  hasWarnings?: boolean
  error?: string
}

const SYNC_ROUTE = "/api/calendar/timetable/sync"
const POLL_INTERVAL_MS = 2000
const POLL_TIMEOUT_MS = 120_000

export interface ConnectOptions {
  /** Frontend path to land on after OAuth. Must be allowlisted by the backend. */
  returnTo?: string
  /** Initiating context (e.g. "sync_timetable", "calendar_plan"). Auto-syncs only when omitted or "sync_timetable". */
  reason?: string
  /** Optional OAuth scope choice for faculty ("readonly" default vs "events" opt-in). */
  scope?: "events" | "readonly"
}

const ALLOWED_RETURN_TO = new Set(["/", "/dashboard", "/settings/calendar"])

/** Consume ?calendar=connected at most once across hook instances on a page. */
let calendarConnectedConsumed = false
const PENDING_AUTO_SYNC_KEY = "aura.calendar.pendingAutoSync"
const PENDING_CONNECT_REASON_KEY = "aura.calendar.pendingConnectReason"

function takePendingConnectReason(): string | null {
  if (typeof window === "undefined") return null
  try {
    const reason = sessionStorage.getItem(PENDING_CONNECT_REASON_KEY)
    sessionStorage.removeItem(PENDING_CONNECT_REASON_KEY)
    return reason
  } catch {
    return null
  }
}

function consumeCalendarConnectedFlag(): boolean {
  if (typeof window === "undefined") return false
  if (calendarConnectedConsumed) return false
  const params = new URLSearchParams(window.location.search)
  if (params.get("calendar") !== "connected") return false
  calendarConnectedConsumed = true
  const reason = takePendingConnectReason()
  const shouldAutoSync = reason === null || reason === "sync_timetable"
  try {
    if (shouldAutoSync) {
      sessionStorage.setItem(PENDING_AUTO_SYNC_KEY, "1")
    } else {
      sessionStorage.removeItem(PENDING_AUTO_SYNC_KEY)
    }
  } catch {
    // sessionStorage may be unavailable; in-memory justConnected still works.
  }
  params.delete("calendar")
  const newSearch = params.toString()
  window.history.replaceState(
    {},
    "",
    window.location.pathname + (newSearch ? `?${newSearch}` : ""),
  )
  return shouldAutoSync
}

/** The last step of linking did not work: clear the flag, so a reload does not repeat the message. */
function takeCalendarFailedFlag(): boolean {
  if (typeof window === "undefined") return false
  const params = new URLSearchParams(window.location.search)
  if (params.get("calendar") !== "failed") return false
  params.delete("calendar")
  const newSearch = params.toString()
  window.history.replaceState({}, "", window.location.pathname + (newSearch ? `?${newSearch}` : ""))
  return true
}

function takePendingAutoSync(): boolean {
  if (typeof window === "undefined") return false
  try {
    if (sessionStorage.getItem(PENDING_AUTO_SYNC_KEY) === "1") {
      sessionStorage.removeItem(PENDING_AUTO_SYNC_KEY)
      return true
    }
  } catch {
    return false
  }
  return false
}

function resolveReturnTo(preferred?: string): string {
  const candidate =
    preferred ??
    (typeof window !== "undefined" ? window.location.pathname : "/dashboard")
  return ALLOWED_RETURN_TO.has(candidate) ? candidate : "/dashboard"
}

/**
 * Manages "sync my timetable to Google Calendar": connecting the student's
 * Google account with write access (calendar.events), triggering a sync of
 * their current timetable into recurring weekly events, and disconnecting.
 *
 * Reminder delivery for these events is entirely Google Calendar's job —
 * it already has notification support on desktop, laptop, Android, and
 * iOS, so there's no service-worker/push plumbing needed here (contrast
 * with use-push-notifications.ts, AURA's own separate reminder channel).
 */
export function useGoogleCalendarSync({
  enabled = true,
  requireTimetableSyncScope = true,
}: {
  enabled?: boolean
  requireTimetableSyncScope?: boolean
} = {}) {
  const [status, setStatus] = useState<CalendarSyncStatus>("loading")
  const [syncPhase, setSyncPhase] = useState<CalendarSyncPhase>("idle")
  const [lastSync, setLastSync] = useState<SyncResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [justConnected, setJustConnected] = useState(false)
  const [calendarScope, setCalendarScope] = useState<string | null>(null)
  const [canWriteCalendar, setCanWriteCalendar] = useState(false)
  const operationRef = useRef<AbortController | null>(null)

  const checkStatus = useCallback(async () => {
    if (!enabled || operationRef.current) return
    try {
      const res = await fetch("/api/calendar/status", { cache: "no-store" })
      if (!res.ok) {
        if (!operationRef.current) setStatus("unavailable")
        return
      }
      const data = await res.json()
      if (operationRef.current) return
      if (data.available === false) {
        setStatus("unavailable")
        setCalendarScope(null)
        setCanWriteCalendar(false)
        return
      }
      const rawScope = typeof data.scope === "string" ? data.scope : null
      setCalendarScope(rawScope)
      setCanWriteCalendar(
        Boolean(
          data.can_write_calendar ||
            data.can_sync_timetable ||
            (rawScope && rawScope.includes("calendar.events")),
        ),
      )
      // For students, timetable sync requires write scope (can_sync_timetable).
      // For faculty, `linked` indicates Google Calendar availability/booking
      // connection regardless of whether `can_sync_timetable` is false.
      const canUse =
        requireTimetableSyncScope && "can_sync_timetable" in data
          ? Boolean(data.can_sync_timetable)
          : Boolean(data.linked)
      setStatus(canUse ? "connected" : "not_connected")
    } catch {
      if (!operationRef.current) setStatus("unavailable")
    }
  }, [enabled, requireTimetableSyncScope])

  useEffect(() => {
    if (!enabled) return
    // OAuth callback redirects to {return_to}?calendar=connected.
    // sessionStorage keeps the pending auto-sync if a later hook instance
    // mounts after the URL flag was already consumed (e.g. chat CTA card).
    if (consumeCalendarConnectedFlag()) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setJustConnected(true)
    } else if (takePendingAutoSync()) {
      setJustConnected(true)
    }
    if (takeCalendarFailedFlag()) {
      setError("Google Calendar was not connected. Grant calendar access in the same browser. To switch accounts or replace an older connection, disconnect it first.")
    }
    void checkStatus()
    return () => {
      operationRef.current?.abort()
      operationRef.current = null
    }
  }, [enabled, checkStatus])

  // Re-check when the tab becomes visible again so Connect CTAs in chat
  // don't stay stuck on "not connected" after the user linked elsewhere.
  useEffect(() => {
    if (!enabled) return
    const refresh = () => {
      if (document.visibilityState === "visible") void checkStatus()
    }
    document.addEventListener("visibilitychange", refresh)
    window.addEventListener("focus", refresh)
    return () => {
      document.removeEventListener("visibilitychange", refresh)
      window.removeEventListener("focus", refresh)
    }
  }, [enabled, checkStatus])

  const connect = useCallback(async (opts?: ConnectOptions) => {
    setError(null)
    try {
      sessionStorage.removeItem(PENDING_AUTO_SYNC_KEY)
      if (opts?.reason) {
        sessionStorage.setItem(PENDING_CONNECT_REASON_KEY, opts.reason)
      } else {
        sessionStorage.removeItem(PENDING_CONNECT_REASON_KEY)
      }
    } catch {
      // sessionStorage may be unavailable
    }
    try {
      const returnTo = resolveReturnTo(opts?.returnTo)
      const params = new URLSearchParams({ return_to: returnTo })
      if (opts?.scope) {
        params.set("scope", opts.scope)
      }
      const res = await fetch(`/api/calendar/connect?${params.toString()}`, {
        cache: "no-store",
      })
      const data = await res.json()
      if (!res.ok || !data.url) {
        setError(data.detail || data.error || "Could not start Google Calendar connection.")
        return
      }
      // Full-page navigation to Google's consent screen — the OAuth
      // callback redirects back to return_to?calendar=connected when done.
      window.location.href = data.url
    } catch {
      setError("Network error while starting the Google Calendar connection.")
    }
  }, [])

  const sync = useCallback(async () => {
    if (!enabled || operationRef.current) return
    const controller = new AbortController()
    operationRef.current = controller
    setStatus("syncing")
    setSyncPhase("queued")
    setError(null)
    setLastSync(null)
    try {
      const res = await fetch(SYNC_ROUTE, { method: "POST", signal: controller.signal })
      const data = (await res.json().catch(() => ({}))) as {
        detail?: string
        error?: string
        job_id?: string
        created?: number
        updated?: number
        removed?: number
        errors?: string[]
      }
      if (!res.ok) {
        if (!controller.signal.aborted) {
          setSyncPhase("failed")
          setError(data.detail || data.error || "Failed to sync your timetable.")
        }
        return
      }
      if (res.status !== 202 && !data.job_id) {
        if (!controller.signal.aborted) {
          setLastSync(data)
          setSyncPhase("completed")
        }
        return
      }

      if (typeof data.job_id !== "string" || !data.job_id) {
        setSyncPhase("failed")
        setError("The calendar service did not return a sync job.")
        return
      }
      const params = new URLSearchParams({ job_id: data.job_id })
      const deadline = Date.now() + POLL_TIMEOUT_MS
      while (!controller.signal.aborted && Date.now() < deadline) {
        const poll = await fetch(`${SYNC_ROUTE}?${params}`, { cache: "no-store", signal: controller.signal })
        if (!poll.ok) {
          setSyncPhase("failed")
          setError("Could not check the progress of your calendar sync.")
          return
        }
        const job = (await poll.json().catch(() => null)) as SyncPollResult | null
        if (controller.signal.aborted) return
        if (!job) {
          setSyncPhase("failed")
          setError("Received an invalid sync status response.")
          return
        }
        if (job.state === "completed") {
          const { created, updated, removed, hasWarnings } = job
          setLastSync({ created, updated, removed, errors: hasWarnings ? ["Some events could not be synced."] : [] })
          setSyncPhase("completed")
          return
        }
        if (job.state === "failed") {
          setSyncPhase("failed")
          setError(job.error || "Could not sync your timetable. Please try again.")
          return
        }
        if (job.phase === "queued" || job.phase === "running") {
          setSyncPhase(job.phase)
        } else if (job.state === "syncing") {
          setSyncPhase("running")
        }
        await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS))
      }
      if (!controller.signal.aborted) {
        setSyncPhase("running")
        setError("Your timetable sync is still running. Check Google Calendar again shortly.")
      }
    } catch {
      if (!controller.signal.aborted) {
        setSyncPhase("failed")
        setError("Network error while syncing your timetable.")
      }
    } finally {
      if (operationRef.current === controller) {
        operationRef.current = null
        if (!controller.signal.aborted) setStatus("connected")
      }
    }
  }, [enabled])

  // Right after the OAuth connect flow finishes, automatically run the
  // first sync so the student doesn't have to click twice — connect, then
  // immediately see their classes land on their calendar.
  useEffect(() => {
    if (justConnected && status === "connected") {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setJustConnected(false)
      try {
        sessionStorage.removeItem(PENDING_AUTO_SYNC_KEY)
      } catch {
        // ignore
      }
      void sync()
    }
  }, [justConnected, status, sync])

  const disconnect = useCallback(async () => {
    if (!enabled || operationRef.current) return
    const controller = new AbortController()
    operationRef.current = controller
    setStatus("syncing")
    setError(null)
    try {
      const res = await fetch("/api/calendar/disconnect", { method: "DELETE", signal: controller.signal })
      if (controller.signal.aborted) return
      if (!res.ok) {
        const data = (await res.json().catch(() => null)) as { error?: string; detail?: string } | null
        setError(data?.error || data?.detail || "Could not disconnect Google Calendar.")
        setStatus("connected")
        return
      }
      setLastSync(null)
      setSyncPhase("idle")
      setStatus("not_connected")
    } catch {
      if (!controller.signal.aborted) {
        setError("Network error while disconnecting.")
        setStatus("connected")
      }
    } finally {
      if (operationRef.current === controller) operationRef.current = null
    }
  }, [enabled])

  return {
    status,
    syncPhase,
    lastSync,
    error,
    justConnected,
    calendarScope,
    canWriteCalendar,
    connect,
    sync,
    disconnect,
  }
}
