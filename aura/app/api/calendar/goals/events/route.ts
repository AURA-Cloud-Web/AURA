import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
import {
  DEFAULT_CALENDAR_PROXY_TIMEOUT_MS,
  isFetchTimeoutError,
} from "@/lib/api/calendar-proxy"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

export const dynamic = "force-dynamic"

export async function GET(req: Request) {
  const session = await getServerSession(authOptions)
  const user = session?.user
  if (!user?.erpId || !user.role || user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let token: string | null
  try {
    token = signSessionInternalJwt(user)
    if (!token) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
    }
  } catch (err) {
    console.error("[calendar/goals/events] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  const upstreamController = new AbortController()
  const onClientAbort = () => {
    upstreamController.abort(req.signal.reason ?? new DOMException("Request aborted", "AbortError"))
  }
  if (req.signal.aborted) {
    onClientAbort()
  } else {
    req.signal.addEventListener("abort", onClientAbort, { once: true })
  }
  const handshakeTimer = setTimeout(() => {
    upstreamController.abort(new DOMException("SSE connect timed out", "TimeoutError"))
  }, DEFAULT_CALENDAR_PROXY_TIMEOUT_MS)

  let backendRes: Response
  try {
    backendRes = await fetch(backendUrl("/calendar/goals/events"), {
      method: "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "text/event-stream",
      },
      cache: "no-store",
      signal: upstreamController.signal,
    })
  } catch (err) {
    clearTimeout(handshakeTimer)
    req.signal.removeEventListener("abort", onClientAbort)
    if (isFetchTimeoutError(err)) {
      console.warn("[calendar/goals/events] SSE handshake timed out or aborted")
      return NextResponse.json({ error: "Calendar goal events timed out" }, { status: 504 })
    }
    console.error("[calendar/goals/events] backend unreachable:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
  clearTimeout(handshakeTimer)

  if (!backendRes.ok || !backendRes.body) {
    req.signal.removeEventListener("abort", onClientAbort)
    return NextResponse.json(
      { error: "Calendar goal events unavailable." },
      { status: backendRes.ok ? 502 : backendRes.status },
    )
  }

  const reader = backendRes.body.getReader()
  let cancelled = false
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          if (value) controller.enqueue(value)
        }
      } catch (err) {
        if (!cancelled) {
          console.error("[calendar/goals/events] stream relay error:", err)
        }
      } finally {
        req.signal.removeEventListener("abort", onClientAbort)
        reader.releaseLock()
        if (!cancelled) controller.close()
      }
    },
    cancel() {
      cancelled = true
      req.signal.removeEventListener("abort", onClientAbort)
      upstreamController.abort()
      return reader.cancel().catch(() => {})
    },
  })

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
    },
  })
}
