import { matchesExpectedAccount } from "@/lib/api/account-guard"
import { getServerSession } from "next-auth"
import { cookies } from "next/headers"
import { z } from "zod"

import { pausedFeatureResponse } from "@/lib/api/paused-feature"
import { backendUrl, type BackendChatRequest } from "@/lib/api/backend"
import { authOptions } from "@/lib/auth/options"
import { signInternalJwt } from "@/lib/auth/internal-jwt"
import {
  readOrMintGuestCookies,
  guestErpId,
  guestSource,
  guestCookieOptions,
  GUEST_ID_COOKIE,
  GUEST_SECRET_COOKIE,
} from "@/lib/auth/guest-identity"

export const maxDuration = 60

// Cookie identifying an anonymous guest browser (no Google sign-in). It
// carries no PII — just a random id — and lets the backend's daily guest quota
// (see server/rag/pipeline/rate_limiter.py) key on a stable per-browser
// identity instead of resetting on every request. See lib/auth/guest-identity.ts
// (SEC-07) for why this is now two HMAC-bound cookies instead of one.

const historyTurnSchema = z.object({
  role: z.enum(["user", "assistant"]),
  content: z.string().max(20_000),
})

const studentProfileSchema = z.object({
  name: z.string().max(200).optional(),
  branch: z.string().max(200).optional(),
  year: z.string().max(50).optional(),
  semester: z.string().max(50).optional(),
  interests: z.string().max(1000).optional(),
})

const nullishToUndef = <T extends z.ZodTypeAny>(schema: T) =>
  schema.nullish().transform((v): z.infer<T> | undefined => (v === null ? undefined : v))

const calendarActionSchema = z
  .object({
    taskId: nullishToUndef(z.string().min(1).max(128)),
    planRevision: nullishToUndef(z.number().int().nonnegative()),
    planHash: nullishToUndef(z.string().min(1).max(128)),
    decision: z.enum([
      "confirm",
      "cancel",
      "modify",
      "alternatives",
      "approve",
      "reject",
      "reschedule",
    ]),
    note: nullishToUndef(z.string().max(2000)),
    slotIndex: nullishToUndef(z.number().int().nonnegative()),
    goalId: nullishToUndef(z.string().min(1).max(128)),
    goalRevision: nullishToUndef(z.number().int().nonnegative()),
    bookingId: nullishToUndef(z.string().min(1).max(128)),
    bookingRevision: nullishToUndef(z.number().int().nonnegative()),
    startAt: nullishToUndef(z.string().min(10).max(64)),
    endAt: nullishToUndef(z.string().min(10).max(64)),
    reason: nullishToUndef(z.string().max(500)),
  })
  .refine(
    // The same rule as CalendarActionInput in server/api/schemas.py.
    (v) => (Boolean(v.taskId) && v.planRevision !== undefined)
      || (Boolean(v.bookingId) && ["confirm", "cancel", "reschedule"].includes(v.decision)),
    { message: "calendarAction requires taskId + planRevision, or bookingId to confirm, cancel or reschedule" },
  )

const requestSchema = z.object({
  question: z.string().min(1, "question is required").max(2000),
  history: z.array(historyTurnSchema).max(20).optional(),
  summary: z.string().max(20_000).optional(),
  threadId: z.string().max(64).optional(),
  studentProfile: studentProfileSchema.optional(),
  calendarAction: calendarActionSchema.optional(),
})

function sseLine(data: unknown): string {
  return `data: ${JSON.stringify(data)}\n\n`
}

function toLineNumber(v: unknown): number | undefined {
  if (typeof v === "number" && Number.isFinite(v)) return v
  if (typeof v === "string" && v.trim() !== "" && !Number.isNaN(Number(v))) {
    return Number(v)
  }
  return undefined
}

function normaliseSource(
  s:
    | string
    | {
        file?: string
        url?: string
        title?: string
        path?: string
        start_line?: number | string | null
        end_line?: number | string | null
        startLine?: number | string | null
        endLine?: number | string | null
        visibility?: string
        authorization?: string[]
      },
): {
  file: string
  title?: string
  path?: string
  startLine?: number
  endLine?: number
  visibility?: string
  authorization?: string[]
} | null {
  if (typeof s === "string") return { file: s }
  if (s && typeof s === "object") {
    const file = s.file || s.url || s.path || ""
    if (file) {
      return {
        file,
        title: s.title,
        path: s.path || undefined,
        startLine: toLineNumber(s.startLine ?? s.start_line),
        endLine: toLineNumber(s.endLine ?? s.end_line),
        visibility: s.visibility,
        authorization: s.authorization,
      }
    }
  }
  return null
}

export async function POST(req: Request) {
  try {
    return await handleChatPost(req)
  } catch (err) {
    // Avoid Next's bare "Internal Server Error" text/plain body — clients that
    // expect JSON/SSE otherwise surface SyntaxError: Unexpected token 'I'...
    console.error("[chat] unhandled error:", err)
    return Response.json(
      { error: "Something went wrong while processing your request.", code: "INTERNAL" },
      { status: 500 },
    )
  }
}

async function handleChatPost(req: Request): Promise<Response> {
  // Leave time to close the stream before the host cuts the function off.
  const deadline = AbortSignal.timeout((maxDuration - 2) * 1000)
  const session = await getServerSession(authOptions)
  const member = session?.user?.erpId && session.user.role && session.user.role !== "guest" ? session.user : null
  if (!matchesExpectedAccount(req, member?.email)) {
    return Response.json({ error: "Your session changed. Sign in again before sending." }, { status: member ? 409 : 401 })
  }

  // Signed-in accounts use their real erpId/role. Everyone else is treated as
  // an anonymous guest identified by a long-lived cookie. Both are subject to
  // the server's daily question limit (low without a personal API key, higher
  // with one) - the limit itself is enforced and reported by the backend.
  let identity: {
    role: "student" | "faculty" | "admin" | "guest"
    erpId: string
    department?: string
    email?: string
    fullName?: string
    currentYear?: number
    currentSem?: number
    currentSec?: string
    currentLabGroup?: string
    facultyInitials?: string
  }

  if (session?.user?.erpId && session.user.role) {
    identity = {
      role: session.user.role,
      erpId: session.user.erpId,
      department: session.user.department,
      email: session.user.email ?? undefined,
      fullName: session.user.fullName,
      currentYear: session.user.currentYear,
      currentSem: session.user.currentSem,
      currentSec: session.user.currentSec,
      currentLabGroup: session.user.currentLabGroup,
      facultyInitials: session.user.facultyInitials,
    }
  } else {
    const cookieStore = await cookies()
    const guestCookies = readOrMintGuestCookies(cookieStore)
    if (guestCookies.isNew) {
      const opts = guestCookieOptions()
      cookieStore.set(GUEST_ID_COOKIE, guestCookies.guestId, opts)
      cookieStore.set(GUEST_SECRET_COOKIE, guestCookies.guestSecret, opts)
    }
    identity = { role: "guest", erpId: guestErpId(guestCookies) }
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return new Response("Invalid JSON", { status: 400 })
  }

  const parsed = requestSchema.safeParse(body)
  if (!parsed.success) {
    return new Response("Invalid request", { status: 400 })
  }

  let internalToken: string
  try {
    internalToken = signInternalJwt({
      role: identity.role,
      erpId: identity.erpId,
      department: identity.department,
      email: identity.email,
      fullName: identity.fullName,
      currentYear: identity.currentYear,
      currentSem: identity.currentSem,
      currentSec: identity.currentSec,
      currentLabGroup: identity.currentLabGroup,
      facultyInitials: identity.facultyInitials,
      guestSource: identity.role === "guest" ? guestSource(req.headers) : undefined,
    })
  } catch (err) {
    console.error("[chat] failed to mint internal JWT:", err)
    return Response.json(
      { error: "Authentication is temporarily unavailable", code: "INTERNAL" },
      { status: 500 },
    )
  }

  // Map studentProfile → userProfile for FastAPI. History is the client's
  // unsummarised tail — the backend's ConversationMemory folds the rest into
  // `summary` — so forward it as-is rather than re-truncating here.
  const payload: BackendChatRequest = {
    question: parsed.data.question,
    history: parsed.data.history,
    summary: parsed.data.summary,
    threadId: parsed.data.threadId,
    studentProfile: parsed.data.studentProfile,
    ...(parsed.data.calendarAction ? { calendarAction: parsed.data.calendarAction } : {}),
  }

  let backendRes: Response
  try {
    backendRes = await fetch(backendUrl("/chat/stream"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${internalToken}`,
      },
      body: JSON.stringify({
        question: payload.question,
        history: payload.history,
        summary: payload.summary,
        threadId: payload.threadId,
        userProfile: payload.studentProfile,
        ...(payload.calendarAction ? { calendarAction: payload.calendarAction } : {}),
      }),
      signal: AbortSignal.any([req.signal, deadline]),
    })
  } catch (err) {
    if (deadline.aborted) return new Response("The reply took too long. Please try again.", { status: 504 })
    console.error("[chat] backend unreachable:", err)
    return new Response("Backend unavailable", { status: 502 })
  }

  if (backendRes.status === 429 && backendRes.headers.get("X-Aura-Shed-By") === "backend") {
    return Response.json({ code: "IP_RATE_LIMITED" }, {
      status: 429,
      headers: { "X-Aura-Shed-By": "backend", "Retry-After": backendRes.headers.get("Retry-After") ?? "60" },
    })
  }

  if (backendRes.status === 429) {
    // The backend's explanation names the limit and how to raise it, and is
    // written for end users, so relay it rather than a fixed string.
    const body = (await backendRes.json().catch(() => null)) as { detail?: unknown } | null
    const detail =
      typeof body?.detail === "string" && body.detail ? body.detail : "Question limit reached"
    return new Response(detail, {
      status: 429,
      headers: {
        "X-Quota-Scope": backendRes.headers.get("X-Quota-Scope") ?? "identity",
        ...(backendRes.headers.has("Retry-After") ? { "Retry-After": backendRes.headers.get("Retry-After")! } : {}),
      },
    })
  }

  if (backendRes.status === 503 && backendRes.headers.get("X-Aura-Shed-By") === "backend") {
    return Response.json({ code: "ADMISSION_OVERLOADED" }, {
      status: 503,
      headers: { "X-Aura-Shed-By": "backend", "Retry-After": backendRes.headers.get("Retry-After") ?? "5" },
    })
  }

  const paused = await pausedFeatureResponse(backendRes)
  if (paused) return paused

  if (backendRes.headers.get("X-Error-Code") === "KEY_LOAD_FAILED") {
    return Response.json(
      { error: "AURA could not load your saved API keys. Please retry or update them in Settings." },
      { status: 503 },
    )
  }

  if (!backendRes.ok) {
    const text = await backendRes.text().catch(() => "")
    console.error("[chat] backend error:", backendRes.status, text)
    return new Response(text || backendRes.statusText || "Backend error", {
      status: backendRes.status,
      headers: { "Content-Type": backendRes.headers.get("Content-Type") || "text/plain" },
    })
  }

  if (!backendRes.body) {
    console.error("[chat] backend returned no body for stream")
    return new Response("Invalid backend response", { status: 502 })
  }

  // Relay the backend SSE stream token-by-token instead of buffering the whole
  // answer (the old /chat proxy faked streaming by emitting one big delta).
  // text-delta / personal-data-flag / summary-update / thread-continuation and
  // [DONE] pass through untouched; citation events are re-normalised so the
  // client keeps its camelCased, side-drawer-ready Citation shape.
  const encoder = new TextEncoder()
  const decoder = new TextDecoder()

  const reader = backendRes.body.getReader()
  let cancelled = false
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      let buffer = ""
      let completed = false
      const emit = (raw: string) => {
        if (cancelled || completed) return
        const out = relaySseEvent(raw)
        if (out) {
          controller.enqueue(encoder.encode(out))
          completed = out === "data: [DONE]\n\n"
        }
      }

      try {
        controller.enqueue(encoder.encode(": connected\n\n"))
        while (!cancelled && !completed) {
          const { done, value } = await reader.read()
          buffer += decoder.decode(value, { stream: !done })
          const events = buffer.split(/\r?\n\r?\n/)
          buffer = events.pop() ?? ""
          for (const event of events) emit(event.replaceAll("\r\n", "\n"))
          if (done) {
            if (buffer.trim()) emit(buffer.replaceAll("\r\n", "\n"))
            break
          }
        }
      } catch {
        if (!cancelled && !req.signal.aborted) console.warn("[chat] interrupted upstream stream")
      } finally {
        if (!completed && !cancelled && !req.signal.aborted) {
          controller.enqueue(encoder.encode(sseLine({
            type: "error", code: deadline.aborted ? "STREAM_TIMEOUT" : "STREAM_INTERRUPTED",
          })))
        }
        if (!cancelled) void reader.cancel().catch(() => {})
        reader.releaseLock()
        if (!cancelled) controller.close()
      }
    },
    cancel() {
      // Client disconnected — tear down the upstream connection.
      cancelled = true
      return reader.cancel().catch(() => {})
    },
  })

  const quotaHeader = backendRes.headers.get("X-Quota-Remaining")
  const quotaLimitHeader = backendRes.headers.get("X-Quota-Limit")
  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "X-Accel-Buffering": "no",
      ...(quotaHeader ? { "X-Quota-Remaining": quotaHeader } : {}),
      ...(quotaLimitHeader ? { "X-Quota-Limit": quotaLimitHeader } : {}),
    },
  })
}

// Transforms one raw SSE event from the backend into the event forwarded to the
// browser. Returns null for events with no data payload. Citation events are
// re-normalised (snake_case → camelCased Citation); every other event type
// (text-delta, personal-data-flag, summary-update, thread-continuation,
// calendar-action, …) is forwarded unchanged.
function relaySseEvent(rawEvent: string): string | null {
  const data = rawEvent
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).replace(/^ /, ""))
    .join("\n")

  if (!data) return rawEvent.startsWith(":") ? ": keep-alive\n\n" : null
  if (data === "[DONE]") return "data: [DONE]\n\n"

  let parsed: unknown
  try {
    parsed = JSON.parse(data)
  } catch {
    // Unrecognised payload — forward verbatim rather than dropping it.
    return `data: ${data}\n\n`
  }

  if (
    parsed &&
    typeof parsed === "object" &&
    (parsed as { type?: unknown }).type === "citations"
  ) {
    const raw = (parsed as { citations?: unknown[] }).citations ?? []
    const citations = raw
      .map((c) => normaliseSource(c as Parameters<typeof normaliseSource>[0]))
      .filter((c): c is NonNullable<ReturnType<typeof normaliseSource>> => c !== null)
    return sseLine({ type: "citations", citations })
  }

  return sseLine(parsed)
}
