import { NextResponse } from "next/server"
import { proxyAdmin } from "@/lib/api/admin-proxy"

export async function POST(_req: Request, { params }: { params: Promise<{ id: string; action: string }> }) {
  const { id, action } = await params
  if (!/^\d{1,18}$/.test(id) || (action !== "retry" && action !== "dismiss")) {
    return NextResponse.json({ error: "Not found" }, { status: 404 })
  }
  return proxyAdmin("POST", `/calendar-failures/${id}/${action}`)
}
