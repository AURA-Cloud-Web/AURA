import { NextRequest, NextResponse } from "next/server"
import { z } from "zod"

import { proxyDevices } from "@/lib/api/devices-proxy"

const schema = z.union([z.object({ id: z.string().min(1).max(64) }), z.object({ others: z.literal(true) })])

export async function POST(req: NextRequest) {
  const parsed = schema.safeParse(await req.json().catch(() => null))
  if (!parsed.success) return NextResponse.json({ error: "Choose a device to sign out." }, { status: 400 })
  return proxyDevices(req, "id" in parsed.data ? { id: parsed.data.id } : {})
}
