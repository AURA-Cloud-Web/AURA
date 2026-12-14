import { NextRequest, NextResponse } from "next/server"
import { proxyCalendarRequest } from "@/lib/api/calendar-proxy"

const ALLOWED_RETURN_TO = new Set(["/", "/dashboard", "/settings/calendar"])
const ALLOWED_SCOPES = new Set(["events", "readonly"])

export async function GET(req: NextRequest) {
  const requested = req.nextUrl.searchParams.get("return_to") ?? "/dashboard"
  const returnTo = ALLOWED_RETURN_TO.has(requested) ? requested : "/dashboard"

  const scope = req.nextUrl.searchParams.get("scope")
  if (scope !== null && !ALLOWED_SCOPES.has(scope)) {
    return NextResponse.json({ error: "Invalid calendar OAuth scope." }, { status: 400 })
  }

  const params = new URLSearchParams({ return_to: returnTo })
  if (scope) {
    params.set("scope", scope)
  }

  return proxyCalendarRequest("GET", `/calendar/connect?${params.toString()}`, {
    fallbackError: "Failed to start calendar connection",
    signal: req.signal,
  })
}
