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
  const daysStr = searchParams.get("days")
  const days = daysStr ? parseInt(daysStr, 10) : 7

  if (isNaN(days) || days <= 0 || days > 90) {
    return NextResponse.json({ error: "Days must be between 1 and 90" }, { status: 400 })
  }

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl(`/admin/stats/users?days=${days}`), {
      headers: {
        Authorization: `Bearer ${internalToken}`,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch user stats" }, { status: res.status })
      }
      return NextResponse.json({ error: await backendDetail(res, "Failed to fetch user stats") }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    console.error("[admin API] fetch user stats error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
