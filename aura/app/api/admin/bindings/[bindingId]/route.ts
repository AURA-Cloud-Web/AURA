import { backendDetail } from "@/lib/api/backend-detail"
import { NextResponse } from "next/server"
import { getServerSession } from "next-auth"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"

export async function DELETE(
  req: Request,
  { params }: { params: Promise<{ bindingId: string }> }
) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const { bindingId } = await params
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(bindingId)) {
    return NextResponse.json({ error: "Invalid binding ID format" }, { status: 400 })
  }

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl(`/admin/bindings/${encodeURIComponent(bindingId)}`), {
      method: "DELETE",
      headers: {
        Authorization: `Bearer ${internalToken}`,
      },
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to revoke binding" }, { status: res.status })
      }
      return NextResponse.json({ error: await backendDetail(res, "Failed to revoke binding") }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    console.error("[admin API] delete error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}