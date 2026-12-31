import { NextResponse } from "next/server"
import { z } from "zod"

import { proxyAdmin } from "@/lib/api/admin-proxy"

const bodySchema = z.object({ email: z.string().trim().email().max(320) })

export async function POST(req: Request) {
  const parsed = bodySchema.safeParse(await req.json().catch(() => null))
  if (!parsed.success) return NextResponse.json({ error: "Enter a full email, like name@dau.ac.in." }, { status: 400 })
  return proxyAdmin("POST", "/users/two-factor/reset", parsed.data)
}
