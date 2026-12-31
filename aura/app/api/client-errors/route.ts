import { NextResponse } from "next/server"
import { z } from "zod"

import { guestSource } from "@/lib/auth/guest-identity"
import { sendErrorReport } from "@/lib/api/error-reports"

const MAX_BYTES = 8 * 1024
const MAX_A_MINUTE = 60

const schema = z.object({
  kind: z.string().min(1).max(200),
  message: z.string().max(500),
  page: z.string().max(200),
  stack: z.string().max(3000),
})

let minute = 0
let count = 0
const clients = new Map<string, number>()

/**
 * Errors from the browser. Open to guests and people signing in, whose pages can fail
 * too, so it is small, limited, and only takes what AURA's own pages send.
 */
export async function POST(req: Request) {
  if (req.headers.get("sec-fetch-site") !== "same-origin") {
    return NextResponse.json({ error: "Forbidden" }, { status: 403 })
  }
  const now = Math.floor(Date.now() / 60_000)
  if (now !== minute) {
    minute = now
    count = 0
    clients.clear()
  }
  const client = guestSource(req.headers) ?? "unknown"
  const used = clients.get(client) ?? 0
  if (used >= 10 || count >= MAX_A_MINUTE) return NextResponse.json({ error: "Too many reports" }, { status: 429 })
  clients.set(client, used + 1)
  count++

  const text = await req.text()
  if (text.length > MAX_BYTES) return NextResponse.json({ error: "Too large" }, { status: 413 })
  let body: unknown = null
  try {
    body = JSON.parse(text)
  } catch {
    // Answered as invalid below.
  }
  const parsed = schema.safeParse(body)
  if (!parsed.success) return NextResponse.json({ error: "Invalid report" }, { status: 400 })

  const { kind, message, page, stack } = parsed.data
  await sendErrorReport({ source: "browser", kind, message, location: page, stack })
  return new NextResponse(null, { status: 204 })
}
