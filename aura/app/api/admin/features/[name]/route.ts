import { NextResponse } from "next/server"

import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function PUT(req: Request, { params }: { params: Promise<{ name: string }> }) {
  const body = (await req.json().catch(() => null)) as { on?: unknown } | null
  if (typeof body?.on !== "boolean") return NextResponse.json({ error: "Say on or off." }, { status: 400 })
  return proxyAdmin("PUT", `/features/${encodeURIComponent((await params).name)}`, { on: body.on })
}
