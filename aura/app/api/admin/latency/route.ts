import { backendDetail } from "@/lib/api/backend-detail"
import { NextResponse } from "next/server"
import { getServerSession } from "next-auth"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"

export async function GET(req: Request) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const { searchParams } = new URL(req.url)
  const hoursStr = searchParams.get("hours")
  const hours = hoursStr ? parseInt(hoursStr, 10) : 24

  if (isNaN(hours) || hours <= 0 || hours > 720) {
    return NextResponse.json({ error: "Hours must be between 1 and 720" }, { status: 400 })
  }

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl(`/admin/latency?hours=${hours}`), {
      headers: {
        Authorization: `Bearer ${internalToken}`,
      },
      // Using no-store to avoid caching the metrics response
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch latency stats" }, { status: res.status })
      }
      return NextResponse.json({ error: await backendDetail(res, "Failed to fetch latency stats") }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    console.error("[admin API] fetch latency error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
