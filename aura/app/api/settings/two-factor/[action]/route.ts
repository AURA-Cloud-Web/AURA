import { NextResponse } from "next/server"

import { changeTwoFactor } from "@/lib/api/two-factor-proxy"

export async function POST(req: Request, { params }: { params: Promise<{ action: string }> }) {
  const { action } = await params
  if (action !== "setup" && action !== "enable" && action !== "disable") {
    return NextResponse.json({ error: "Not found" }, { status: 404 })
  }
  return changeTwoFactor(req, action)
}
