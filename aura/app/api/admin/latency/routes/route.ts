import { NextResponse } from "next/server"
import { getServerSession } from "next-auth"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { backendUrl } from "@/lib/api/backend"

export async function GET() {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl("/admin/latency/routes"), {
      headers: { Authorization: `Bearer ${internalToken}` },
      cache: "no-store",
      signal: AbortSignal.timeout(15_000),
    })
    if (!res.ok) {
      return NextResponse.json({ error: "Failed to fetch route latency" }, { status: res.status })
    }
    return NextResponse.json(await res.json())
  } catch (err) {
    console.error("[admin API] fetch route latency error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}
