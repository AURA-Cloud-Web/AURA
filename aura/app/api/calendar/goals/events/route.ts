import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"

import { backendUrl } from "@/lib/api/backend"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { authOptions } from "@/lib/auth/options"

export const dynamic = "force-dynamic"

export async function GET(req: Request) {
  const session = await getServerSession(authOptions)
  const user = session?.user
  if (!user?.erpId || !user.role || user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  let token: string
  try {
    token = signInternalJwt({
      role: user.role,
      erpId: user.erpId,
      department: user.department,
      email: user.email ?? undefined,
      fullName: user.fullName,
      currentYear: user.currentYear,
      currentSem: user.currentSem,
      currentSec: user.currentSec,
      currentLabGroup: user.currentLabGroup,
      facultyInitials: user.facultyInitials,
    })
  } catch (err) {
    console.error("[calendar/goals/events] failed to mint internal JWT:", err)
    return NextResponse.json({ error: "Internal server error" }, { status: 500 })
  }

  let backendRes: Response
  try {
    backendRes = await fetch(backendUrl("/calendar/goals/events"), {
      method: "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "text/event-stream",
      },
      cache: "no-store",
      signal: req.signal,
    })
  } catch (err) {
    console.error("[calendar/goals/events] backend unreachable:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }

  if (!backendRes.ok || !backendRes.body) {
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
        reader.releaseLock()
        if (!cancelled) controller.close()
      }
    },
    cancel() {
      cancelled = true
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
