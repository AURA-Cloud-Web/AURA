import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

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
    const res = await fetch(backendUrl("/timetable/me"), {
      method: "GET",
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal,
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch timetable" }, { status: res.status })
      }
      let errDetail = "Failed to fetch timetable"
      try {
        const errJson = await res.json()
        if (errJson?.detail) errDetail = errJson.detail
      } catch {
        // ignore parse failure, use default message
      }
      return NextResponse.json({ error: errDetail }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    if (isFetchTimeoutError(err)) {
      console.warn("[timetable/me] GET timed out")
      return NextResponse.json({ error: "Timetable request timed out" }, { status: 504 })
    }
    console.error("[timetable/me] GET failed:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  } finally {
    cleanup()
  }
}
