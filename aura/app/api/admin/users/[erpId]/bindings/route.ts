import { NextResponse } from "next/server"
import { getServerSession } from "next-auth"
import { z } from "zod"
import { forwardIdempotencyKey } from "@/lib/api/idempotency"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import { BACKEND_TIMEOUT_MS, backendUrl } from "@/lib/api/backend"

const ERP_ID_RE = /^[A-Za-z0-9_.-]{1,64}$/

function isValidErpId(erpId: string): boolean {
  return (
    ERP_ID_RE.test(erpId) &&
    erpId !== "." &&
    erpId !== ".." &&
    !erpId.includes("..")
  )
}

const bindingSchema = z.object({
  binding: z.string().min(1).max(512),
  expires_at: z.string().max(64).nullable().optional(),
})

export async function GET(
  req: Request,
  { params }: { params: Promise<{ erpId: string }> }
) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const { erpId } = await params
  if (!isValidErpId(erpId)) {
    return NextResponse.json({ error: "Invalid ERP ID format" }, { status: 400 })
  }

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl(`/admin/users/${encodeURIComponent(erpId)}/bindings`), {
      headers: {
        Authorization: `Bearer ${internalToken}`,
      },
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to fetch bindings" }, { status: res.status })
      }
      const errText = await res.text().catch(() => "")
      return NextResponse.json({ error: errText || "Failed to fetch bindings" }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    console.error("[admin API] fetch error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}

export async function POST(
  req: Request,
  { params }: { params: Promise<{ erpId: string }> }
) {
  const session = await getServerSession(authOptions)
  if (!session?.user || !isAdminUser(session.user)) {
    return NextResponse.json({ error: "Forbidden: Admin access required" }, { status: 403 })
  }

  const { erpId } = await params
  if (!isValidErpId(erpId)) {
    return NextResponse.json({ error: "Invalid ERP ID format" }, { status: 400 })
  }
  let rawBody: unknown
  try {
    rawBody = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const parsed = bindingSchema.safeParse(rawBody)
  if (!parsed.success) {
    return NextResponse.json({ error: "Invalid binding payload" }, { status: 400 })
  }
  const body = parsed.data

  const internalToken = await signInternalJwt({
    role: "admin",
    erpId: session.user.erpId,
    department: session.user.department,
    email: session.user.email ?? undefined,
  })

  try {
    const res = await fetch(backendUrl(`/admin/users/${encodeURIComponent(erpId)}/bindings`), {
      method: "POST",
      headers: {
        ...forwardIdempotencyKey(req),
        "Content-Type": "application/json",
        Authorization: `Bearer ${internalToken}`,
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })

    if (!res.ok) {
      // Do not forward raw backend 5xx bodies — they can leak internals.
      if (res.status >= 500) {
        return NextResponse.json({ error: "Failed to add binding" }, { status: res.status })
      }
      const errText = await res.text().catch(() => "")
      return NextResponse.json({ error: errText || "Failed to add binding" }, { status: res.status })
    }

    const data = await res.json()
    return NextResponse.json(data)
  } catch (err) {
    console.error("[admin API] post error:", err)
    return NextResponse.json({ error: "Backend unavailable" }, { status: 502 })
  }
}