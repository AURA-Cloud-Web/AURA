import { getServerSession } from "next-auth"
import { NextRequest, NextResponse } from "next/server"

import { authOptions } from "@/lib/auth/options"
import { backendUrl } from "@/lib/api/backend"
import {
  createBackendTimeoutSignal,
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"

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
    const res = await fetch(backendUrl("/timetable/me/changes"), {
      method: "GET",
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal,
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch timetable changes" }, { status: res.status })
      }
      let errMsg = "Failed to fetch timetable changes"
      try {
        const errJson = await res.json()
        if (typeof errJson?.detail === "string" && errJson.detail) errMsg = errJson.detail
        else if (typeof errJson?.error === "string" && errJson.error) errMsg = errJson.error
      } catch {
        const errText = await res.text().catch(() => "")
        if (errText) errMsg = errText
      }
      return NextResponse.json({ error: errMsg }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[timetable/changes] GET timed out")
      return NextResponse.json({ error: "Timetable changes request timed out" }, { status: 504 })
    }
    console.error("[timetable/changes] GET failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}

/** Add/replace/remove one entry on the caller's own timetable — the
 * dashboard's counterpart to asking AURA in chat. See
 * server/api/routes/timetable_routes.py::add_my_timetable_change for why
 * this can write straight through with no separate confirm step: the
 * dashboard form submit already is the confirmation. */
export async function POST(request: NextRequest) {
  const session = await getServerSession(authOptions)
  const token = signSessionInternalJwt(session?.user)
  if (!token) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let body: unknown
  try {
    body = await request.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const { signal, cleanup } = createBackendTimeoutSignal(
    DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
    request.signal,
  )

  try {
    const res = await fetch(backendUrl("/timetable/me/changes"), {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
      signal,
    })

    if (!res.ok) {
      let errDetail = "Failed to save timetable change"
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
      console.warn("[timetable/changes] POST timed out")
      return NextResponse.json({ error: "Timetable change request timed out" }, { status: 504 })
    }
    console.error("[timetable/changes] POST failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
