import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"
import { z } from "zod"

import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

const SYNC_MUTATION_TIMEOUT_MS = 45_000

const syncTriggerSchema = z.object({
  scope: z.enum(["full", "subject"]).optional(),
  subject_code: z.string().trim().min(1).max(64).optional(),
})

const unsyncBodySchema = z.object({
  keep_events: z.boolean().optional(),
})

type PublicSyncState = "idle" | "syncing" | "completed" | "failed"
type ActiveSyncPhase = "queued" | "running"

interface BackendSyncStatus {
  status?: unknown
  created?: unknown
  updated?: unknown
  removed?: unknown
  errors?: unknown
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0
}

function publicSyncState(status: unknown): PublicSyncState {
  if (status === "PENDING" || status === "RUNNING") return "syncing"
  if (status === "COMPLETED") return "completed"
  if (status === "FAILED" || status === "CANCELLED") return "failed"
  return "idle"
}

function activeSyncPhase(status: unknown): ActiveSyncPhase | undefined {
  if (status === "PENDING") return "queued"
  if (status === "RUNNING") return "running"
  return undefined
}

export async function GET(): Promise<Response>
export async function GET(request: Request): Promise<Response>
export async function GET(request?: Request): Promise<Response> {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const jobId = request ? new URL(request.url).searchParams.get("job_id") : null
    const query = jobId ? `?${new URLSearchParams({ job_id: jobId })}` : ""
    const res = await fetch(backendUrl(`/calendar/timetable/sync/status${query}`), {
      cache: "no-store",
      headers: { Authorization: `Bearer ${token}` },
      signal,
    })
    if (!res.ok) {
      return NextResponse.json({ error: "Could not check calendar sync" }, { status: res.status })
    }

    const data = (await res.json()) as BackendSyncStatus
    const phase = activeSyncPhase(data.status)
    return NextResponse.json({
      state: publicSyncState(data.status),
      ...(phase ? { phase } : {}),
      created: count(data.created),
      updated: count(data.updated),
      removed: count(data.removed),
      hasWarnings: Array.isArray(data.errors) && data.errors.length > 0,
    })
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[calendar/timetable/sync] GET timed out")
      return NextResponse.json({ error: "Calendar sync status timed out" }, { status: 504 })
    }
    console.error("[calendar/timetable/sync] GET failed:", err)
    return NextResponse.json({ error: "Calendar sync status unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}

export async function POST(): Promise<Response>
export async function POST(request: Request): Promise<Response>
export async function POST(request?: Request): Promise<Response> {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let forwardBody: z.infer<typeof syncTriggerSchema> | undefined
  if (request) {
    const rawText = await request.text().catch(() => "")
    if (rawText.trim()) {
      let jsonBody: unknown
      try {
        jsonBody = JSON.parse(rawText)
      } catch {
        return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
      }
      const parsed = syncTriggerSchema.safeParse(jsonBody)
      if (!parsed.success) {
        return NextResponse.json(
          { error: parsed.error.issues[0]?.message ?? "Invalid sync parameters." },
          { status: 400 },
        )
      }
      if (parsed.data.scope !== undefined || parsed.data.subject_code !== undefined) {
        forwardBody = parsed.data
      }
    }
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    SYNC_MUTATION_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const res = await fetch(backendUrl("/calendar/timetable/sync"), {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        ...(forwardBody ? { "Content-Type": "application/json" } : {}),
      },
      ...(forwardBody ? { body: JSON.stringify(forwardBody) } : {}),
      signal,
    })
    if (!res.ok) {
      let errDetail = "Failed to sync timetable"
      try {
        const errJson = await res.json()
        if (errJson?.detail) errDetail = errJson.detail
      } catch {
        // ignore
      }
      return NextResponse.json({ error: errDetail }, { status: res.status })
    }
    return NextResponse.json(await res.json(), { status: res.status })
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[calendar/timetable/sync] POST timed out")
      return NextResponse.json({ error: "Timetable sync timed out" }, { status: 504 })
    }
    console.error("[calendar/timetable/sync] POST failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}

export async function DELETE(): Promise<Response>
export async function DELETE(request: Request): Promise<Response>
export async function DELETE(request?: Request): Promise<Response> {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let keepEvents: boolean | undefined
  if (request) {
    const qp = new URL(request.url).searchParams.get("keep_events")
    if (qp === "true") keepEvents = true
    else if (qp === "false") keepEvents = false

    if (keepEvents === undefined) {
      const rawText = await request.text().catch(() => "")
      if (rawText.trim()) {
        try {
          const parsed = unsyncBodySchema.safeParse(JSON.parse(rawText))
          if (!parsed.success) {
            return NextResponse.json({ error: "Invalid unsync payload" }, { status: 400 })
          }
          keepEvents = parsed.data.keep_events
        } catch {
          return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
        }
      }
    }
  }

  const query = keepEvents !== undefined ? `?keep_events=${String(keepEvents)}` : ""
  const { signal, cleanup } = createBackendTimeoutSignal(
    SYNC_MUTATION_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const res = await fetch(backendUrl(`/calendar/timetable/sync${query}`), {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
      signal,
    })
    if (!res.ok) {
      return NextResponse.json({ error: "Failed to unsync timetable" }, { status: res.status })
    }
    return NextResponse.json(await res.json())
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[calendar/timetable/sync] DELETE timed out")
      return NextResponse.json({ error: "Timetable unsync timed out" }, { status: 504 })
    }
    console.error("[calendar/timetable/sync] DELETE failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
