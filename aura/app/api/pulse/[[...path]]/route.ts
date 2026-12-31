import { NextResponse } from "next/server"
import { proxyCalendarRequest, readJsonBody } from "@/lib/api/calendar-proxy"

/** AURA reads the text before it is posted, which can take longer than a plain request. */
export const maxDuration = 45

const ROUTES: { method: string; path: RegExp; failure: string; timeoutMs?: number }[] = [
  { method: "GET", path: /^$/, failure: "Campus Pulse didn't load. Please try again." },
  { method: "GET", path: /^\/subjects$/, failure: "The search didn't work. Please try again." },
  { method: "GET", path: /^\/subject$/, failure: "The reviews didn't load. Please try again." },
  {
    method: "POST", path: /^\/drafts$/, timeoutMs: 40_000,
    failure: "AURA couldn't check your text right now. Nothing was posted. Please try again.",
  },
  { method: "POST", path: /^\/drafts\/[0-9a-f-]{36}\/publish$/, failure: "That didn't go through. Please try again." },
  { method: "DELETE", path: /^\/drafts\/[0-9a-f-]{36}$/, failure: "The draft wasn't deleted. It disappears by itself in five minutes." },
  { method: "POST", path: /^\/reports$/, failure: "Your report wasn't sent. Please try again." },
  { method: "POST", path: /^\/issues\/\d{1,15}\/votes$/, failure: "Your answer wasn't saved. Please try again." },
]

async function forward(req: Request, { params }: { params: Promise<{ path?: string[] }> }) {
  const method = req.method as "GET" | "POST" | "DELETE"
  const path = ((await params).path ?? []).map((part) => `/${part}`).join("")
  const route = ROUTES.find((one) => one.method === method && one.path.test(path))
  if (!route) return NextResponse.json({ error: "Not found" }, { status: 404 })

  let body: unknown
  if (method === "POST" && !path.endsWith("/publish")) {
    const parsed = await readJsonBody(req)
    if (!parsed.ok) return parsed.response
    body = parsed.data
  }
  return proxyCalendarRequest(method, `/pulse${path}${method === "GET" ? new URL(req.url).search : ""}`, {
    body,
    fallbackError: route.failure,
    timeoutMs: route.timeoutMs,
    signal: req.signal,
  })
}

export { forward as GET, forward as POST, forward as DELETE }
