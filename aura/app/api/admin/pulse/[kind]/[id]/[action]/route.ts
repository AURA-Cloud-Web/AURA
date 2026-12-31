import { NextResponse } from "next/server"

import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function POST(_req: Request, { params }: { params: Promise<{ kind: string; id: string; action: string }> }) {
  const { kind, id, action } = await params
  if (!/^(review|issue)$/.test(kind) || !/^\d{1,15}$/.test(id) || !/^(hide|show)$/.test(action)) {
    return NextResponse.json({ error: "Not found" }, { status: 404 })
  }
  return proxyAdmin("POST", `/pulse/${kind}/${id}/${action}`)
}
