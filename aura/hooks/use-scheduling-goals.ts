"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import type {
  AutomationLevel,
  GoalActionHistoryItem,
  GoalDashboardData,
  GoalNotification,
  GoalRecommendation,
  GoalRevision,
  GoalStatus,
  SchedulingGoal,
} from "@/lib/chat-types"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { toastError, toastSuccess } from "@/lib/toast"

export type GoalActionType =
  | "pause"
  | "resume"
  | "cancel"
  | "evaluate"
  | "replan"
  | "approve"
  | "reject"

export interface CreateGoalInput {
  title: string
  description?: string
  subject?: string
  target_minutes: number
  target_sessions?: number
  preferred_session_minutes?: number
  deadline_at?: string
  priority?: number
  automation_level?: AutomationLevel
}

const EMPTY_DASHBOARD: GoalDashboardData = {
  goals: [],
  pending_approvals: [],
  recommendations: [],
  notifications: [],
  action_history: [],
  automation_policy: null,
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

function normalizeDashboardPayload(raw: unknown): GoalDashboardData {
  if (Array.isArray(raw)) {
    return { ...EMPTY_DASHBOARD, goals: raw as SchedulingGoal[] }
  }
  if (!raw || typeof raw !== "object") return EMPTY_DASHBOARD
  const obj = raw as Partial<GoalDashboardData>
  return {
    goals: Array.isArray(obj.goals) ? obj.goals : [],
    pending_approvals: Array.isArray(obj.pending_approvals) ? obj.pending_approvals : [],
    recommendations: Array.isArray(obj.recommendations) ? obj.recommendations : [],
    notifications: Array.isArray(obj.notifications) ? obj.notifications : [],
    action_history: Array.isArray(obj.action_history) ? obj.action_history : [],
    automation_policy: obj.automation_policy ?? null,
  }
}

/** What a goal turns into when the action succeeds. The other actions need the planner's answer. */
const STATUS_AFTER: Partial<Record<GoalActionType, GoalStatus>> = {
  pause: "PAUSED",
  resume: "ACTIVE",
  cancel: "CANCELLED",
}

const SSE_RETRY_BACKOFF_MS = [3_000, 6_000, 15_000, 30_000]

export function useSchedulingGoals({
  enabled = true,
  statusFilter,
  streamEvents = true,
}: { enabled?: boolean; statusFilter?: GoalStatus | "ALL"; streamEvents?: boolean } = {}) {
  const [dashboard, setDashboard] = useState<GoalDashboardData>(EMPTY_DASHBOARD)
  const [loading, setLoading] = useState(enabled)
  const [hasLoadedOnce, setHasLoadedOnce] = useState(false)
  const [busyGoalId, setBusyGoalId] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const controllerRef = useRef<AbortController | null>(null)

  const refetch = useCallback(async (opts?: { refresh?: boolean }) => {
    if (!enabled) return
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setLoading(true)
    setError(null)
    try {
      const qs = new URLSearchParams()
      if (statusFilter && statusFilter !== "ALL") qs.set("status", statusFilter)
      if (opts?.refresh) qs.set("refresh", "true")
      const query = qs.toString() ? `?${qs.toString()}` : ""
      const res = await fetch(`/api/calendar/goals${query}`, {
        cache: "no-store",
        signal: controller.signal,
      })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to load scheduling goals."))
      }
      const data = normalizeDashboardPayload(await res.json())
      setDashboard(data)
      setHasLoadedOnce(true)
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return
      setError(err instanceof Error ? err.message : "Failed to load scheduling goals.")
    } finally {
      if (controllerRef.current === controller) {
        setLoading(false)
      }
    }
  }, [enabled, statusFilter])

  useEffect(() => {
    if (!enabled) return
    let active = true
    queueMicrotask(() => {
      if (active) void refetch()
    })

    const onChanged = () => {
      void refetch()
    }
    const onFocus = () => {
      void refetch()
    }
    window.addEventListener("aura:calendar-goals-changed", onChanged)
    window.addEventListener("focus", onFocus)

    return () => {
      active = false
      controllerRef.current?.abort()
      window.removeEventListener("aura:calendar-goals-changed", onChanged)
      window.removeEventListener("focus", onFocus)
    }
  }, [enabled, refetch])

  useEffect(() => {
    if (!enabled || !streamEvents || typeof EventSource === "undefined") return
    let active = true
    let eventSource: EventSource | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let reconnectAttempt = 0

    const isSnapshotEvent = (event?: Event): boolean => {
      if (!event || !("data" in event)) return false
      const raw = (event as MessageEvent).data
      if (typeof raw !== "string" || !raw) return false
      try {
        const parsed = JSON.parse(raw) as { snapshot?: boolean; type?: string }
        return Boolean(parsed?.snapshot) || parsed?.type === "goals_snapshot"
      } catch {
        return false
      }
    }

    const connectSse = () => {
      if (!active || !streamEvents || typeof EventSource === "undefined") return
      try {
        eventSource = new EventSource("/api/calendar/goals/events")
        const refreshOnEvent = (event?: Event) => {
          if (!active || isSnapshotEvent(event)) return
          void refetch()
        }
        eventSource.onopen = () => {
          reconnectAttempt = 0
        }
        for (const eventName of [
          "goal_created",
          "goal_progress_updated",
          "replanning",
          "recommendation_ready",
          "approval_required",
          "partial_failure",
        ]) {
          eventSource.addEventListener(eventName, refreshOnEvent)
        }
        eventSource.onmessage = refreshOnEvent
        eventSource.onerror = () => {
          eventSource?.close()
          eventSource = null
          if (!active) return
          const delayMs =
            SSE_RETRY_BACKOFF_MS[Math.min(reconnectAttempt, SSE_RETRY_BACKOFF_MS.length - 1)]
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
      eventSource?.close()
    }
  }, [enabled, streamEvents, refetch])

  const createGoal = useCallback(
    async (input: CreateGoalInput) => {
      setCreating(true)
      setError(null)
      try {
        const key = idempotencyKey("goal", input)
        const res = await fetch("/api/calendar/goals", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
          body: JSON.stringify(input),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to create scheduling goal."))
        }
        settleIdempotencyKey(key)
        toastSuccess("Scheduling goal created")
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to create scheduling goal."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setCreating(false)
      }
    },
    [refetch],
  )

  const updateGoal = useCallback(
    async (goalId: string, patch: Partial<CreateGoalInput>) => {
      setBusyGoalId(goalId)
      setError(null)
      try {
        const res = await fetch(`/api/calendar/goals/${encodeURIComponent(goalId)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to update scheduling goal."))
        }
        toastSuccess("Goal updated")
        await refetch()
        return true
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to update scheduling goal."
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyGoalId(null)
      }
    },
    [refetch],
  )

  const runGoalAction = useCallback(
    async (
      goalId: string,
      action: GoalActionType,
      opts?: { revision?: number; reason?: string },
    ) => {
      setBusyGoalId(goalId)
      setError(null)
      // Show the new status at once, and put the old one back if it is not saved.
      const before = dashboard.goals.find((g) => g.goal_id === goalId)?.status
      const showStatus = (status: GoalStatus | undefined) => {
        if (!status) return
        setDashboard((prev) => ({
          ...prev,
          goals: prev.goals.map((g) => (g.goal_id === goalId ? { ...g, status } : g)),
        }))
      }
      showStatus(STATUS_AFTER[action])
      try {
        const res = await fetch(`/api/calendar/goals/${encodeURIComponent(goalId)}/action`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            action,
            ...(opts?.revision !== undefined ? { revision: opts.revision } : {}),
            ...(opts?.reason !== undefined ? { reason: opts.reason } : {}),
          }),
        })
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, `Failed to ${action} goal.`))
        }
        const actionLabels: Record<GoalActionType, string> = {
          pause: "Goal paused",
          resume: "Goal resumed",
          cancel: "Goal cancelled",
          evaluate: "Goal evaluated",
          replan: "Replan generated",
          approve: "Plan approved",
          reject: "Plan rejected",
        }
        toastSuccess(actionLabels[action])
        await refetch()
        return true
      } catch (err) {
        showStatus(before)
        const msg = err instanceof Error ? err.message : `Failed to ${action} goal.`
        setError(msg)
        toastError(msg)
        return false
      } finally {
        setBusyGoalId(null)
      }
    },
    [dashboard.goals, refetch],
  )

  const markNotificationRead = useCallback(
    async (notificationId: string) => {
      setDashboard((prev) => ({
        ...prev,
        notifications: prev.notifications.map((n) =>
          n.notification_id === notificationId
            ? { ...n, read_at: new Date().toISOString() }
            : n,
        ),
      }))
      try {
        const res = await fetch(
          `/api/calendar/goals/notifications/${encodeURIComponent(notificationId)}/read`,
          { method: "POST" },
        )
        if (!res.ok) {
          throw new Error(await readErrorMessage(res, "Failed to dismiss notification."))
        }
      } catch (err) {
        toastError(err instanceof Error ? err.message : "Failed to dismiss notification.")
        await refetch()
      }
    },
    [refetch],
  )

  const disableAutomation = useCallback(async () => {
    setError(null)
    try {
      const res = await fetch("/api/calendar/automation-policy/disable", { method: "POST" })
      if (!res.ok) {
        throw new Error(await readErrorMessage(res, "Failed to disable automation."))
      }
      toastSuccess("Proactive automation disabled")
      await refetch()
      return true
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to disable automation."
      setError(msg)
      toastError(msg)
      return false
    }
  }, [refetch])

  return {
    dashboard,
    goals: dashboard.goals,
    pendingApprovals: dashboard.pending_approvals as GoalRevision[],
    recommendations: dashboard.recommendations as GoalRecommendation[],
    notifications: dashboard.notifications as GoalNotification[],
    actionHistory: dashboard.action_history as GoalActionHistoryItem[],
    automationPolicy: dashboard.automation_policy ?? null,
    loading: enabled && loading,
    hasLoadedOnce,
    refreshing: enabled && loading && hasLoadedOnce,
    creating,
    busyGoalId,
    error,
    refetch,
    createGoal,
    updateGoal,
    runGoalAction,
    markNotificationRead,
    disableAutomation,
  }
}
