import { backendDetail } from "@/lib/api/backend-detail"
import { NextResponse } from "next/server"
import { getServerSession } from "next-auth"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"

export async function GET() {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const internalToken = signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl("/bug-report/admin/stats"), {
      headers: { Authorization: `Bearer ${internalToken}` },
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch bug report stats" }, { status: res.status })
      }
      return NextResponse.json({ error: await backendDetail(res, "Failed to fetch bug report stats") }, { status: res.status })
    }

    return NextResponse.json(await res.json())
  } catch (err) {
    console.error("[admin API] fetch bug report stats error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
