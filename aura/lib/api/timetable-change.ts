import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { authOptions } from "@/lib/auth/options"
import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
  isValidIdSegment,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"

const ACTIONS = {
  remove: { method: "DELETE", path: "", failure: "Failed to remove timetable change" },
  restore: { method: "POST", path: "/restore", failure: "Failed to restore timetable change" },
} as const

/** Removes or restores one of the caller's own timetable changes. The backend
 * scopes both to the caller's own erp_id, so the `id` in the path can only
 * ever affect the signed-in student's own timetable. */
export async function forwardTimetableChange(request: Request, id: string, action: keyof typeof ACTIONS) {
  const { method, path, failure } = ACTIONS[action]
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }
  if (!isValidIdSegment(id)) {
    return NextResponse.json({ error: "Invalid change ID." }, { status: 400 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    request?.signal,
  )

  try {
    const res = await fetch(backendUrl(`/timetable/me/changes/${encodeURIComponent(id)}${path}`), {
      method,
      headers: { Authorization: `Bearer ${token}` },
      signal,
    })

    if (!res.ok) {
      let errDetail: string = failure
      try {
        const errJson = await res.json()
        if (errJson?.detail) errDetail = errJson.detail
      } catch {
        // ignore parse failure
      }
      return NextResponse.json({ error: errDetail }, { status: res.status })
    }

    return NextResponse.json(await res.json())
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn(`[timetable/changes/:id] ${action} timed out`)
      return NextResponse.json({ error: "Request timed out" }, { status: 504 })
    }
    console.error(`[timetable/changes/:id] ${action} failed:`, err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
