import { getServerSession } from "next-auth"
import { NextResponse } from "next/server"
import { answerProviders } from "@/lib/answer-provider"
import { z } from "zod"

import { matchesExpectedAccount } from "@/lib/api/account-guard"
import { authOptions } from "@/lib/auth/options"
import { MAX_MESSAGES_PER_THREAD } from "@/lib/chat-history"
import { changeDeletedForUser, getHistoryForUser, HistoryStoreError, saveThreadsForUser } from "@/lib/db/chat-db"

const MAX_THREADS = 10

const nullishToUndef = <T extends z.ZodTypeAny>(schema: T) =>
  schema.nullish().transform((v): z.infer<T> | undefined => (v === null ? undefined : v))

const historyMessageSchema = z.object({
  role: z.enum(["user", "assistant"]),
  content: z.string().max(20_000),
  timestamp: z.number().optional(),
  is_personal_data: z.boolean().optional(),
  answer_provider: nullishToUndef(z.enum(answerProviders)),
  is_error: z.boolean().optional(),
  error_code: z.string().max(64).optional(),
  error_action: nullishToUndef(z.enum(["add_api_key", "sign_in"])),
  limit_type: nullishToUndef(z.enum(["token_limit", "key_limit", "auth_rejected"])),
  calendar_action: nullishToUndef(
    z.object({
      type: nullishToUndef(
        z.enum([
          "booking",
          "booking_confirmation",
          "appointment_booking",
          "group_meeting",
          "connect_required",
          "timetable_sync",
          "timetable_sync_confirmation",
          "confirmation_required",
          "calendar_plan",
        ]),
      ),
      event_title: nullishToUndef(z.string().max(500)),
      date: nullishToUndef(z.string().max(64)),
      time: nullishToUndef(z.string().max(64)),
      attendees: nullishToUndef(z.array(z.string().max(256)).max(50)),
      status: nullishToUndef(
        z.enum([
          "proposed",
          "pending",
          "pending_confirmation",
          "confirming",
          "confirmed",
          "rescheduled",
          "cancelled",
          "completed",
          "failed",
          "expired",
          "PROPOSED",
          "PENDING",
          "PENDING_CONFIRMATION",
          "CONFIRMING",
          "CONFIRMED",
          "RESCHEDULED",
          "CANCELLED",
          "COMPLETED",
          "FAILED",
          "EXPIRED",
        ]),
      ),
      calendar_link: nullishToUndef(z.string().max(2048)),
      description: nullishToUndef(z.string().max(2000)),
      provider: nullishToUndef(z.string().max(64)),
      connect_path: nullishToUndef(z.string().max(256)),
      reason: nullishToUndef(z.string().max(500)),
      message: nullishToUndef(z.string().max(2000)),
      event_count: nullishToUndef(z.number().int().nonnegative()),
      action: nullishToUndef(
        z.enum([
          "sync_timetable",
          "unsync_timetable",
          "edit_timetable",
          "confirm_booking",
          "reschedule_booking",
          "cancel_booking",
          "create_group_meeting",
        ]),
      ),
      task_id: nullishToUndef(z.string().max(128)),
      plan_revision: nullishToUndef(z.number().int().nonnegative()),
      plan_hash: nullishToUndef(z.string().max(128)),
      phase: nullishToUndef(
        z.enum([
          "plan_ready",
          "waiting_for_clarification",
          "waiting_for_confirmation",
          "approval_required",
          "executing",
          "verifying",
          "completed",
          "partially_completed",
          "partial_failure",
          "failed",
          "cancelled",
        ]),
      ),
      objective: nullishToUndef(z.string().max(1000)),
      plan_items: nullishToUndef(
        z
          .array(
            z.object({
              action_id: z.string().max(128),
              action_type: z.string().max(64),
              title: z.string().max(500),
              date: z.string().max(64),
              start_time: z.string().max(64),
              end_time: z.string().max(64),
              duration_minutes: z.number().int().nonnegative(),
              calendar_id: nullishToUndef(z.string().max(256)),
              conflict_status: z.string().max(128),
              reason: nullishToUndef(z.string().max(1000)),
              status: nullishToUndef(z.string().max(64)),
              verified: nullishToUndef(z.boolean()),
              html_link: nullishToUndef(z.string().max(2048)),
              error: nullishToUndef(z.string().max(1000)),
              booking_id: nullishToUndef(z.string().max(128)),
              location: nullishToUndef(z.string().max(256)),
              meeting_link: nullishToUndef(z.string().max(2048)),
              attendees: nullishToUndef(z.array(z.string().max(256)).max(50)),
            }),
          )
          .max(32),
      ),
      affected_count: nullishToUndef(z.number().int().nonnegative()),
      alternatives: nullishToUndef(
        z
          .array(
            z.object({
              slot_index: z.number().int().nonnegative(),
              date: z.string().max(64),
              start_time: z.string().max(64),
              end_time: z.string().max(64),
              duration_minutes: z.number().int().nonnegative(),
              reason: nullishToUndef(z.string().max(1000)),
              score: nullishToUndef(z.number()),
              label: nullishToUndef(z.string().max(256)),
              available_count: nullishToUndef(z.number().int().nonnegative()),
              total_count: nullishToUndef(z.number().int().nonnegative()),
              required_available: nullishToUndef(z.boolean()),
              rank_reasons: nullishToUndef(z.array(z.string().max(500)).max(20)),
              completeness: nullishToUndef(z.string().max(64)),
              start_at: nullishToUndef(z.string().max(64)),
              end_at: nullishToUndef(z.string().max(64)),
            }),
          )
          .max(20),
      ),
      clarification: nullishToUndef(
        z.object({
          missing_fields: z.array(z.string().max(128)).max(20),
          prompt: z.string().max(2000),
        }),
      ),
      verification_summary: nullishToUndef(
        z.object({
          verified_count: z.number().int().nonnegative(),
          total_count: z.number().int().nonnegative(),
          notes: z.array(z.string().max(1000)).max(20),
          complete: z.boolean(),
        }),
      ),
      warnings: nullishToUndef(z.array(z.string().max(1000)).max(20)),
      goal_id: nullishToUndef(z.string().max(128)),
      goal_revision: nullishToUndef(z.number().int().nonnegative()),
      automation_level: nullishToUndef(z.number().int().min(0).max(3)),
      goal_progress: nullishToUndef(
        z.object({
          completed_minutes: z.number().int().nonnegative(),
          scheduled_minutes: z.number().int().nonnegative(),
          target_minutes: z.number().int().nonnegative(),
          remaining_minutes: z.number().int().nonnegative(),
          status: z.string().max(32),
        }),
      ),
      explanation: nullishToUndef(
        z.object({
          summary: z.string().max(2000),
          reason_codes: z.array(z.string().max(128)).max(30),
          matched_constraints: z.array(z.string().max(500)).max(30),
          unmet_constraints: z.array(z.string().max(500)).max(30),
          affected_existing_events: z.array(z.string().max(500)).max(30),
        }),
      ),
      recommendations: nullishToUndef(
        z
          .array(
            z.object({
              finding_type: z.string().max(64),
              severity: z.string().max(32),
              title: z.string().max(500),
              description: z.string().max(2000),
              affected_dates: z
                .array(z.string().max(64))
                .max(31)
                .nullish()
                .transform((v) => v ?? []),
              suggested_action: nullishToUndef(z.string().max(500)),
            }),
          )
          .max(20),
      ),
      booking_id: nullishToUndef(z.string().max(128)),
      booking_status: nullishToUndef(z.string().max(64)),
      booking_revision: nullishToUndef(z.number().int().nonnegative()),
      booking_type: nullishToUndef(z.string().max(64)),
      faculty_name: nullishToUndef(z.string().max(256)),
      host_erp_id: nullishToUndef(z.string().max(64)),
      participants: nullishToUndef(
        z
          .array(
            z.object({
              erp_id: nullishToUndef(z.string().max(64)),
              participant_erp_id: nullishToUndef(z.string().max(64)),
              name: nullishToUndef(z.string().max(256)),
              display_name: nullishToUndef(z.string().max(256)),
              full_name: nullishToUndef(z.string().max(256)),
              email: nullishToUndef(z.string().max(320)),
              participant_email: nullishToUndef(z.string().max(320)),
              role: nullishToUndef(z.string().max(64)),
              required: nullishToUndef(z.boolean()),
              rsvp_status: nullishToUndef(z.string().max(64)),
              availability_state: nullishToUndef(z.string().max(64)),
            }),
          )
          .max(50),
      ),
      location: nullishToUndef(z.string().max(256)),
      meeting_link: nullishToUndef(z.string().max(2048)),
      duration_minutes: nullishToUndef(z.number().int().nonnegative()),
      availability_summary: nullishToUndef(
        z.object({
          total_participants: nullishToUndef(z.number().int().nonnegative()),
          available_count: nullishToUndef(z.number().int().nonnegative()),
          required_available: nullishToUndef(z.boolean()),
          completeness: nullishToUndef(z.string().max(64)),
          status_label: nullishToUndef(z.string().max(128)),
          privacy_note: nullishToUndef(z.string().max(500)),
        }),
      ),
      completeness: nullishToUndef(z.string().max(64)),
    }),
  ),
  // Sources for this turn — previously absent here, so Zod silently
  // stripped citations on every sync and they vanished on reload/thread switch.
  citations: z
    .array(
      z.object({
        file: z.string().max(1024),
        title: nullishToUndef(z.string().max(500)),
        visibility: z.string().max(64).optional(),
        authorization: z.array(z.string().max(128)).max(50).optional(),
        path: z.string().max(1024).optional(),
        startLine: z.number().int().nonnegative().optional(),
        endLine: z.number().int().nonnegative().optional(),
      }),
    )
    .max(50)
    .optional(),
})

const historyThreadSchema = z.object({
  id: z.string().min(1).max(128),
  title: z.string().max(500),
  messages: z.array(historyMessageSchema).max(MAX_MESSAGES_PER_THREAD),
  // Recency + rolling-memory fields — previously stripped by Zod, so the
  // sidebar never got updatedAt from the server and summary was lost on sync.
  updatedAt: z.number().optional(),
  summary: z.string().max(20_000).optional(),
  summaryTurnCount: z.number().int().nonnegative().optional(),
  continuedFromId: z.string().min(1).max(128).optional(),
})

const historySchema = z.object({
  // email in the body is ignored — persistence is bound to the session.
  email: z.string().email().max(320).optional(),
  threads: z.array(historyThreadSchema).max(MAX_THREADS),
  /** Client watermark so out-of-order POSTs cannot overwrite newer history. */
  clientSyncAt: z.number().optional(),
})

export async function POST(req: Request) {
  const session = await getServerSession(authOptions)
  const sessionEmail = session?.user?.email
  if (!sessionEmail || !session?.user?.erpId || !session.user.role || session.user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  if (!matchesExpectedAccount(req, sessionEmail)) {
    return NextResponse.json({ error: "Account changed" }, { status: 409 })
  }

  let body: unknown
  try {
    body = await req.json()
  } catch {
    return NextResponse.json({ error: "Invalid JSON" }, { status: 400 })
  }

  const parsed = historySchema.safeParse(body)
  if (!parsed.success) {
    return NextResponse.json(
      { error: parsed.error.issues[0]?.message || "Invalid input" },
      { status: 400 },
    )
  }

  try {
    const result = await saveThreadsForUser(
      { ...session.user, email: sessionEmail },
      parsed.data.threads,
      parsed.data.clientSyncAt,
    )
    if (!result.ok) {
      return NextResponse.json({ ok: false, reason: result.reason }, { status: 409 })
    }
    return NextResponse.json({ ok: true })
  } catch (err) {
    console.error("[history]", err)
    return NextResponse.json({ error: "Internal server error" }, { status: err instanceof HistoryStoreError ? err.status : 503 })
  }
}

const threadIds = z.array(z.string().min(1).max(128)).max(500).optional()
const deletionsSchema = z.object({
  deletedIds: threadIds,
  restoredIds: threadIds,
  clearedAt: z.number().nonnegative().optional(),
})

/** Deletes chats on all of the person's devices, or takes a deletion back. */
export async function PATCH(req: Request) {
  const session = await getServerSession(authOptions)
  const sessionEmail = session?.user?.email
  if (!sessionEmail || !session?.user?.erpId || !session.user.role || session.user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }
  if (!matchesExpectedAccount(req, sessionEmail)) {
    return NextResponse.json({ error: "Account changed" }, { status: 409 })
  }
  const parsed = deletionsSchema.safeParse(await req.json().catch(() => null))
  if (!parsed.success) return NextResponse.json({ error: "Invalid input" }, { status: 400 })
  try {
    await changeDeletedForUser({ ...session.user, email: sessionEmail }, parsed.data)
    return NextResponse.json({ ok: true })
  } catch (err) {
    console.error("[history PATCH]", err)
    return NextResponse.json({ error: "Your chats could not be deleted." }, { status: err instanceof HistoryStoreError ? err.status : 503 })
  }
}

export async function GET() {
  const session = await getServerSession(authOptions)
  const sessionEmail = session?.user?.email
  if (!sessionEmail || !session?.user?.erpId || !session.user.role || session.user.role === "guest") {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 })
  }

  try {
    const { threads, deletedIds = [], clearedAt = 0 } = await getHistoryForUser({ ...session.user, email: sessionEmail })
    return NextResponse.json({ threads, deletedIds, clearedAt })
  } catch (err) {
    console.error("[history GET]", err)
    return NextResponse.json({ error: "Internal server error" }, { status: err instanceof HistoryStoreError ? err.status : 503 })
  }
}
