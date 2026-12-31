import { NextResponse } from "next/server"
import { backendUrl } from "@/lib/api/backend"

export const dynamic = "force-dynamic"

/**
 * Whether the backend answers yet. The login page asks this when it opens, because
 * the backend sleeps when idle and the first request is what starts it.
 */
export async function GET() {
  let ready = false
  try {
    ready = (await fetch(backendUrl("/health"), { cache: "no-store", signal: AbortSignal.timeout(8_000) })).ok
  } catch {
    // Still starting. The page asks again.
  }
  return NextResponse.json({ ready }, { status: ready ? 200 : 503, headers: { "Cache-Control": "no-store" } })
}
