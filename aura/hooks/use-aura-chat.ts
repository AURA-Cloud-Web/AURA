"use client"

import { isAnswerProvider } from "@/lib/answer-provider"
import { clearDocumentCache } from "@/lib/document-cache"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import type {
  ChatMessage,
  ChatThread,
  Citation,
  StudentProfile,
  CalendarActionData,
  CalendarPlanDecision,
} from "@/lib/chat-types"
import { useSession } from "next-auth/react"
import { expectedAccountHeaders } from "@/lib/api/account-guard"
import { apiFetch } from "@/lib/auth-client"
import { changeUnsentDeletions, chatStorageKeys, chatStorageScope, unsentDeletions } from "@/lib/auth/chat-storage"
import { getUserMessage, toastAppError, toastError, toastRetry, toastSuccess, toastUndo, appErrorFromResponse } from "@/lib/toast"
import { AppError, ErrorCode, isAbortError } from "@/lib/errors"
import { toCalendarSyncAction } from "@/components/features/chat-ui/calendar-sync-presentation"
import { readProfile, writeProfile } from "@/lib/personal-profile"
import { RECORDING_TYPES, recordingName } from "@/lib/recording"
import { loadWhenShown } from "@/lib/shown-again"
import { MAX_SAVED_THREADS, foldedSourceCount, prepareBackendHistory, prepareHistorySnapshot } from "@/lib/chat-history"

const STREAM_ERROR_FALLBACK =
  "Something went wrong while processing your request. Please try again."

const CALENDAR_STATUS_LABELS: Record<string, string> = {
  planning: "Planning…",
  retrieving_context: "Retrieving calendar context…",
  checking_conflicts: "Checking conflicts…",
  checking_availability: "Checking availability…",
  finding_common_slots: "Finding common free slots…",
  plan_ready: "Plan ready",
  waiting_for_clarification: "Waiting for clarification…",
  waiting_for_confirmation: "Waiting for confirmation…",
  booking_proposed: "Preparing booking proposal…",
  booking_confirmed: "Booking confirmed",
  booking_rescheduled: "Booking rescheduled",
  booking_cancelled: "Booking cancelled",
  approval_required: "Approval required…",
  executing: "Executing…",
  verifying: "Verifying…",
  completed: "Completed",
  partially_completed: "Partially completed",
  partial_failure: "Partial failure",
  failed: "Failed",
  cancelled: "Cancelled",
  goal_created: "Goal created…",
  evaluating: "Evaluating goal progress…",
  recommendation_ready: "Recommendations ready",
  replanning: "Replanning schedule…",
  goal_progress_updated: "Goal progress updated",
  action_completed: "Action completed",
  verification_completed: "Verification completed",
  warning: "Scheduling warning",
}

function resolveCalendarStatusLabel(chunk: Record<string, unknown>): string | undefined {
  const label = typeof chunk.label === "string" ? chunk.label.trim() : ""
  if (label && label !== "Thinking…") return label
  const phase = typeof chunk.phase === "string" ? chunk.phase.toLowerCase() : ""
  return CALENDAR_STATUS_LABELS[phase]
}

interface StoredThread extends ChatThread {
  messages: ChatMessage[]
}

const DEFAULT_PROFILE: StudentProfile = {
  name: "",
  program: "",
  year: "",
  interests: "",
}

/**
 * Dept codes resolved server-side from the student's ERP id (see
 * server/api/identity_routes.py / academic_scope_persist.py) mapped to the
 * same display labels the RAG pipeline uses (retrieval_pipeline.py). Used to
 * auto-fill the profile modal's Program field so a student never has to type
 * something the system already knows from their ERP id.
 */
const DEPT_TO_PROGRAM_LABEL: Record<string, string> = {
  ICT: "B.Tech. (ICT)",
  ICTCS: "B.Tech. (ICT)",
  MnC: "B.Tech. (MnC)",
  EVD: "B.Tech. (EVD)",
  CSAI: "B.Tech. (CS and AI)",
  ECEAI: "B.Tech. (ECE-AI)",
  BSMSDS: "BS-MS (Data Science & Artificial Intelligence)",
  BSMSIT: "BS-MS (Information Technology)",
  MTech: "M.Tech. (ICT)",
  MScIT: "M.Sc. (IT)",
  MScDS: "M.Sc. (Data Science)",
  PhD: "Ph.D.",
}

function ordinalYearLabel(year: number): string {
  const suffix =
    year === 1 ? "st" : year === 2 ? "nd" : year === 3 ? "rd" : "th"
  return `${year}${suffix} year`
}

function uid(): string {
  return Math.random().toString(36).slice(2, 10)
}

function deriveTitle(text: string): string {
  const clean = text.trim().replace(/\s+/g, " ")
  return clean.length > 40 ? `${clean.slice(0, 40)}…` : clean || "New chat"
}

/** Last-activity timestamp for sidebar ordering / server merge. */
function threadUpdatedAt(messages: ChatMessage[] | undefined, fallback = Date.now()): number {
  if (!messages || messages.length === 0) return fallback
  for (let i = messages.length - 1; i >= 0; i--) {
    const ts = messages[i]?.timestamp
    if (typeof ts === "number" && ts > 0) return ts
  }
  return fallback
}

// Older clients saved onboarding as an assistant turn, sometimes as its
// own chat. Normalize both history sources before they compete by recency.
const LEGACY_NAME_PROMPT =
  "Welcome to DAU! I noticed you haven't set your preferred name yet. What would you like me to call you?"

function restoreThread(thread: StoredThread): StoredThread[] {
  const stored = Array.isArray(thread.messages) ? thread.messages : []
  const first = stored[0]
  const hadPrompt = first?.role === "assistant" && first.content === LEGACY_NAME_PROMPT
  const messages = hadPrompt ? stored.slice(1) : stored
  if (hadPrompt && !messages.length) return []

  const legacyTitle = thread.title === "Welcome to AURA" || thread.title === deriveTitle(LEGACY_NAME_PROMPT)
  const question = messages.find((message) => message.role === "user")
  return [{
    ...thread,
    messages,
    title: legacyTitle && question ? deriveTitle(question.content) : thread.title,
    updatedAt: thread.updatedAt ?? threadUpdatedAt(messages, 0),
    ...(hadPrompt && thread.summaryTurnCount
      ? { summaryTurnCount: thread.summaryTurnCount - 1 }
      : {}),
  }]
}

function sortThreadsByRecency(threads: StoredThread[]): StoredThread[] {
  return [...threads].sort(
    (a, b) =>
      (b.updatedAt ?? threadUpdatedAt(b.messages, 0)) -
      (a.updatedAt ?? threadUpdatedAt(a.messages, 0)),
  )
}

function toBackendProfile(p: StudentProfile) {
  const out: Record<string, string> = {}
  if (p.name) out.name = p.name.slice(0, 200)
  if (p.program) out.branch = p.program.slice(0, 200)
  if (p.year) out.year = p.year.slice(0, 50)
  if (p.interests) out.interests = p.interests.slice(0, 1000)
  return Object.keys(out).length ? out : undefined
}

/** A question turned away by a full server is sent again this many times. */
const QUEUE_RETRIES = 3
/** Longer waits than this are left to the user. */
const MAX_QUEUE_WAIT_SECONDS = 10
const QUEUE_STATUS = "Lots of students are using AURA right now. You're in the queue…"

function waitFor(seconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, seconds * 1000)
    signal.addEventListener("abort", () => { clearTimeout(timer); resolve() }, { once: true })
  })
}

/** Seconds to wait after a load shed when no usable Retry-After is present. */
const DEFAULT_RETRY_AFTER_SECONDS = 5

export interface ShedSignal {
  /** Which layer shed the request — the edge (429) or backend admission (503). */
  shedBy: "edge" | "backend"
  retryAfterSeconds: number
}

export function parseRetryAfterSeconds(
  value: string | null | undefined,
  fallback = DEFAULT_RETRY_AFTER_SECONDS,
): number {
  if (!value) return fallback
  const seconds = Number(value)
  if (Number.isFinite(seconds) && seconds > 0) return Math.ceil(seconds)
  const at = Date.parse(value)
  if (!Number.isNaN(at)) {
    const delta = Math.ceil((at - Date.now()) / 1000)
    if (delta > 0) return delta
  }
  return fallback
}

/**
 * Distinguishes a capacity shed from the per-identity question quota.
 *
 * The edge sheds with 429 + `EDGE_OVERLOADED` / `X-Aura-Shed-By: edge` and
 * backend admission with 503 + `ADMISSION_OVERLOADED` / `X-Aura-Shed-By:
 * backend`; a real quota exhaustion is a 429 carrying neither. Treating every
 * 429 as quota would zero a guest's counter for the rest of the day over what
 * is actually a transient overload they can retry in seconds.
 *
 * Pass a clone — this consumes the body.
 */
export async function readShedSignal(res: Response): Promise<ShedSignal | null> {
  if (res.status !== 429 && res.status !== 503) return null

  let payload: { code?: string; shedBy?: string; retryAfter?: number } | null = null
  try {
    payload = (await res.json()) as { code?: string; shedBy?: string; retryAfter?: number }
  } catch {
    payload = null
  }

  const shedBy = res.headers.get("X-Aura-Shed-By") ?? payload?.shedBy
  const code = payload?.code
  const isOverload =
    code === "EDGE_OVERLOADED" ||
    code === "ADMISSION_OVERLOADED" ||
    shedBy === "edge" ||
    shedBy === "backend"
  if (!isOverload) return null

  const bodyRetry =
    typeof payload?.retryAfter === "number" && payload.retryAfter > 0
      ? Math.ceil(payload.retryAfter)
      : DEFAULT_RETRY_AFTER_SECONDS

  return {
    shedBy: shedBy === "backend" ? "backend" : "edge",
    retryAfterSeconds: parseRetryAfterSeconds(res.headers.get("Retry-After"), bodyRetry),
  }
}

export function shedErrorFor(shed: ShedSignal): AppError {
  // The automatic retries are already used up, so suggest a real pause.
  const minutes = Math.ceil(shed.retryAfterSeconds / 60)
  return new AppError({
    code: ErrorCode.BACKEND_UNAVAILABLE,
    message:
      "Lots of students are using AURA right now ☀️ " +
      `Please try again in about ${minutes === 1 ? "a minute" : `${minutes} minutes`}. This question wasn't counted.`,
    detail: `shed_by=${shed.shedBy}`,
  })
}

/**
 * Index into `priorMessages` for the start of the unsummarised tail.
 *
 * Always `priorSummaryCount` (clamped to the transcript). Never advance past it:
 * a turn past that pointer is not yet in the summary, so skipping it here would
 * drop it from the model's context entirely. Compaction of an over-long
 * unsummarised span is the backend's job (`AURA_MAX_TAIL_TURNS`); this helper
 * must not invent a second, silent drop.
 */
export function computeHistoryTailStart(
  priorSummaryCount: number,
  priorMessageCount: number,
): number {
  return Math.min(Math.max(priorSummaryCount, 0), priorMessageCount)
}

// Fire-and-forget — never blocks the UI. Coalesces concurrent saves so an
// older in-flight POST cannot overwrite a newer snapshot on the server.
let historySyncSeq = 0
let lastRejectedAccount: string | undefined

function saveHistoryToServer(
  email: string,
  threads: (StoredThread & { messages: ChatMessage[] })[]
): void {
  const payload = prepareHistorySnapshot(threads)
  const seq = ++historySyncSeq
  apiFetch("/api/auth/history", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...expectedAccountHeaders(email) },
    body: JSON.stringify({
      email,
      threads: payload,
      // Monotonic client watermark — server rejects older snapshots.
      clientSyncAt: Math.max(
        Date.now(),
        ...payload.map((t) => t.updatedAt ?? 0),
      ),
    }),
  })
    .then(async (res) => {
      if (seq !== historySyncSeq) return
      if (res.status === 400 || res.status === 413 || res.status === 422) {
        if (lastRejectedAccount === email) toastError("Chat history could not sync. Your changes are only on this device.")
        lastRejectedAccount = email
      } else if (res.ok) lastRejectedAccount = undefined
    })
    .catch(() => { /* ignore network errors */ })
}

class AccountChangedError extends Error {
  constructor() { super("Account changed") }
}

/** Waits before asking for the saved chats again. A sleeping server needs about a minute. */
const HISTORY_RETRY_MS = [2_000, 8_000, 20_000, 40_000]

let deletionQueue: Promise<unknown> = Promise.resolve()

/**
 * Tells the account which chats are gone, or back, so another device that still has them
 * drops them instead of uploading them again. One at a time, so an undo can't overtake
 * the deletion it takes back.
 */
function sendDeletions(email: string, change: { deletedIds?: string[]; restoredIds?: string[]; clearedAt?: number }): Promise<void> {
  const attempt = async () => {
    const res = await apiFetch("/api/auth/history", {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...expectedAccountHeaders(email) },
      body: JSON.stringify(change),
      keepalive: true, // Still sent if the tab closes right after.
    })
    if (res.status === 409) throw new AccountChangedError()
    if (!res.ok) throw new Error("Chats not deleted")
  }
  const sent = deletionQueue.then(() =>
    attempt().catch(async (error) => {
      if (error instanceof AccountChangedError) throw error
      await new Promise((resolve) => setTimeout(resolve, 1200))
      await attempt()
    }),
  )
  deletionQueue = sent.catch(() => {})
  return sent
}

/**
 * Drops this conversation's block from the backend's persistent per-user
 * memory. Clearing or deleting a chat has to reach storage: the block is keyed
 * by thread id and otherwise survives for the full retention window (90 days by
 * default), still being injected into later conversations. Guests are a no-op —
 * they have no stored memory. Failures are surfaced, because silently keeping
 * memory the user asked to delete is a privacy problem, not a cosmetic one.
 */
function requestThreadMemoryDelete(threadId: string, email: string): Promise<Response> {
  return apiFetch(`/api/memory?threadId=${encodeURIComponent(threadId)}`, {
    method: "DELETE",
    headers: expectedAccountHeaders(email),
  })
}

function forgetThreadMemory(threadId: string, email?: string | null): void {
  if (!email || !threadId || typeof threadId !== "string" || !threadId.trim()) return
  requestThreadMemoryDelete(threadId, email)
    .then((res) => {
      if (res.ok || res.status === 409) return
      // One retry after a short delay — the chat is already gone from the
      // user's chat list by the time this runs, so a single transient
      // network/backend blip shouldn't read as a failed deletion.
      return new Promise((resolve) => setTimeout(resolve, 1200))
        .then(() => requestThreadMemoryDelete(threadId, email))
        .then((retryRes) => {
          if (!retryRes.ok && retryRes.status !== 409) {
            toastError("The chat was deleted, but its saved memory couldn't be cleared. Please try again.")
          }
        })
    })
    .catch(() => {
      return new Promise((resolve) => setTimeout(resolve, 1200))
        .then(() => requestThreadMemoryDelete(threadId, email))
        .catch(() => {
          toastError("The chat was deleted, but its saved memory couldn't be cleared. Please try again.")
        })
    })
}

/**
 * Returns a copy of threads with personal-data assistant message content
 * replaced by a redaction placeholder. The live UI state is unaffected —
 * only the copy written to localStorage / the server is redacted.
 */
function redactPersonalDataMessages(threads: StoredThread[]): StoredThread[] {
  return threads.map((t) => ({
    ...t,
    messages: t.messages.map((m) =>
      m.is_personal_data
        ? { ...m, content: "[Personal data — not stored]", citations: undefined, calendar_action: undefined }
        : m.calendar_decision ? { ...m, calendar_decision: undefined } : m
    ),
  }))
}

async function* parseSSEStream(response: Response, signal?: AbortSignal) {
  if (!response.body) throw new Error("No response body")
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {})
        return
      }
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split("\n")
      buffer = lines.pop() || ""
      for (const line of lines) {
        const trimmed = line.trim()
        if (trimmed.startsWith("data:")) {
          const data = trimmed.slice(5).trim()
          if (data === "[DONE]") return
          try {
            yield JSON.parse(data)
          } catch {
            /* skip malformed chunk */
          }
        }
      }
    }
    if (!signal?.aborted) throw AppError.network()
  } finally {
    reader.releaseLock()
  }
}

// Starting guess for an anonymous guest's daily allowance (server default
// AURA_QUOTA_NO_KEY=3). The server's `limit` replaces it on the first response.
const GUEST_DAILY_QUOTA = 3
const GUEST_QUOTA_KEY = "aura-quota-guest"

/**
 * The human-readable reason from a quota 429 body. /api/chat relays the backend's
 * sentence as plain text, but a JSON body ({ error | detail | message }) is
 * accepted too so a raw JSON string is never shown to the user.
 */
export function quotaExplanation(body: string): string | undefined {
  const text = body.trim()
  if (!text) return undefined
  try {
    const parsed = JSON.parse(text) as Record<string, unknown> | null
    if (parsed && typeof parsed === "object") {
      for (const key of ["error", "detail", "message"]) {
        const value = parsed[key]
        if (typeof value === "string" && value.trim()) return value.trim()
      }
      return undefined
    }
  } catch {
    // not JSON: it is the plain-text explanation
  }
  return text
}

/** The guest daily limit last reported by the server, else the starting guess. */
function readGuestLimit(): number {
  try {
    const parsed = JSON.parse(localStorage.getItem(GUEST_QUOTA_KEY) ?? "null") as { limit?: unknown } | null
    if (typeof parsed?.limit === "number" && parsed.limit > 0) return parsed.limit
  } catch {
    // storage unavailable or corrupt: fall through
  }
  return GUEST_DAILY_QUOTA
}

export function useAuraChat() {
  const [threads, setThreads] = useState<StoredThread[]>([])
  const threadsRef = useRef<StoredThread[]>([])
  const deletedThreadsRef = useRef(new Set<string>())
  // The account whose saved chats have been loaded. Nothing is uploaded before that.
  const historyLoadedFor = useRef<string | null>(null)
  /** Deleted and then brought back here, which the server may not know yet. */
  const restoredThreadsRef = useRef(new Set<string>())
  /** When all chats were last deleted here. */
  const clearedAtRef = useRef(0)
  const commitThreads = useCallback((next: StoredThread[]) => {
    threadsRef.current = next
    setThreads(next)
  }, [])
  const [activeThreadId, setActiveThread] = useState<string | null>(null)
  const newChatRequested = useRef(false)
  const activeThreadIdRef = useRef<string | null>(null)
  const setActiveThreadIdState = useCallback((id: string | null) => {
    activeThreadIdRef.current = id
    setActiveThread(id)
  }, [])
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [inputText, setInputText] = useState("")
  const [loading, setLoading] = useState(false)
  const [thinkingStep, setThinkingStep] = useState<string | undefined>(undefined)
  const [isRecording, setIsRecording] = useState(false)
  const [isTranscribing, setIsTranscribing] = useState(false)
  const [recordingVolume, setRecordingVolume] = useState(0)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [activeCitations, setActiveCitations] = useState<Citation[]>([])
  const [studentProfile, setStudentProfile] = useState<StudentProfile>(DEFAULT_PROFILE)
  const profileRef = useRef(DEFAULT_PROFILE)
  /** Goes up with every change made here, so an older answer from the server can't undo it. */
  const profileEdits = useRef(0)
  const accountEpoch = useRef(0)
  const [campusPulseEnabled, setCampusPulseEnabled] = useState(false)
  const [remainingQuota, setRemainingQuotaState] = useState<number | null>(null)
  // Whether today's limit is the higher "own API key" tier (server-reported).
  const [quotaHasOwnKey, setQuotaHasOwnKey] = useState(false)
  // Anonymous guests only: the daily limit the server last reported (or the
  // starting guess), used to persist the local mirror of their counter.
  const guestLimitRef = useRef(GUEST_DAILY_QUOTA)
  const [hydratedScope, setHydratedScope] = useState<string | null>(null)
  const { data: session, status: sessionStatus } = useSession()
  const storageScope = sessionStatus === "loading" ? null : chatStorageScope(session?.user)
  const hasHydrated = storageScope !== null && hydratedScope === storageScope
  const accountEmail = session?.user?.role === "guest" ? null : session?.user?.email
  const keys = chatStorageKeys(storageScope ?? "loading")
  const STORAGE_KEY = keys.threads
  const PROFILE_KEY = keys.profile
  const ACTIVE_THREAD_KEY = keys.active
  const UNSENT_DELETIONS_KEY = keys.unsentDeletions
  const commitProfile = useCallback((next: StudentProfile) => {
    profileRef.current = next
    setStudentProfile(next)
    try {
      localStorage.setItem(PROFILE_KEY, JSON.stringify(next))
    } catch {
      /* unavailable */
    }
  }, [PROFILE_KEY])

  // Daily question policy (enforced server-side, see rate_limiter.py): a low limit
  // without a personal API key, a higher one with one. Signed-in users' numbers
  // come from the server - seeded from GET /api/settings/llm-keys, then replaced by
  // every chat response. Anonymous guests can't save a key and have no endpoint to
  // ask, so their counter is mirrored locally; GUEST_DAILY_QUOTA is only the
  // starting guess until the first server response supplies the real limit.
  // The session is a new object each time the tab is opened again, so go by who
  // is signed in. Otherwise every return to the tab asks for the same numbers.
  const hasAccount = Boolean(session?.user) && session?.user.role !== "guest"
  useEffect(() => {
    if (sessionStatus === "loading") return
    if (hasAccount) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setRemainingQuotaState(null)
      setCampusPulseEnabled(false)
      let cancelled = false
      void (async () => {
        try {
          const res = await fetch("/api/settings/llm-keys", { cache: "no-store" })
          if (!res.ok) return
          const data = (await res.json()) as {
            quota?: { remaining: number | null; ownKey: boolean; campusPulse?: boolean } | null
          }
          if (cancelled || !data.quota) return
          setRemainingQuotaState(data.quota.remaining)
          setQuotaHasOwnKey(Boolean(data.quota.ownKey))
          setCampusPulseEnabled(Boolean(data.quota.campusPulse))
        } catch {
          // Non-fatal: the counter appears after the first answer instead.
        }
      })()
      return () => {
        cancelled = true
      }
    }

    const refreshGuestQuota = () => {
      const date = new Date().toISOString().split("T")[0]
      try {
        const stored = localStorage.getItem(GUEST_QUOTA_KEY)
        if (stored) {
          const parsed = JSON.parse(stored) as { date?: string; count?: number; limit?: number }
          if (parsed.date === date) {
            const max = typeof parsed.limit === "number" ? parsed.limit : GUEST_DAILY_QUOTA
            guestLimitRef.current = max
            setRemainingQuotaState(Math.max(0, max - (parsed.count ?? 0)))
            return
          }
        }
        // New day: everyone starts again from the last limit the server reported.
        guestLimitRef.current = readGuestLimit()
        setRemainingQuotaState(guestLimitRef.current)
        localStorage.setItem(
          GUEST_QUOTA_KEY,
          JSON.stringify({ date, count: 0, limit: guestLimitRef.current }),
        )
      } catch {
        setRemainingQuotaState(GUEST_DAILY_QUOTA)
      }
    }

    refreshGuestQuota()
    const onVisible = () => {
      if (document.visibilityState === "visible") refreshGuestQuota()
    }
    window.addEventListener("focus", refreshGuestQuota)
    document.addEventListener("visibilitychange", onVisible)
    return () => {
      window.removeEventListener("focus", refreshGuestQuota)
      document.removeEventListener("visibilitychange", onVisible)
    }
  }, [hasAccount, storageScope, sessionStatus])

  // Authoritative sync from the server's response (see "quota" SSE event /
  // X-Quota-Remaining header). This is the source of truth — it replaces
  // whatever the client's own optimistic counter believed, so the two can
  // never silently drift apart (which previously could make the UI show
  // "quota reached" far earlier than 10 real questions if the server-side
  // count was already ahead of what the client had locally tracked).
  const syncQuotaFromServer = useCallback((remaining: number, limit?: number, ownKey?: boolean) => {
    setRemainingQuotaState(Math.max(0, remaining))
    if (typeof ownKey === "boolean") setQuotaHasOwnKey(ownKey)
    // Guests' counter is persisted by the effect below, using this limit.
    if (typeof limit === "number" && limit > 0) guestLimitRef.current = limit
  }, [])

  // Persist the last allowance reported by the server.
  useEffect(() => {
    if ((session?.user && session.user.role !== "guest") || remainingQuota === null) return
    const date = new Date().toISOString().split("T")[0]
    const max = guestLimitRef.current
    try {
      localStorage.setItem(
        GUEST_QUOTA_KEY,
        JSON.stringify({ date, count: Math.max(0, max - remainingQuota), limit: max }),
      )
    } catch {
      // storage unavailable: the server remains authoritative
    }
  }, [remainingQuota, session])

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const audioContextRef = useRef<AudioContext | null>(null)
  const animationFrameRef = useRef<number | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  // Set when a turn hard-overflows: the fork target for the NEXT message, so the
  // just-finished answer stays on screen until the user actually continues.
  const pendingContinuationRef = useRef<{ fromId: string; toId: string } | null>(null)
  const lastVolumeUpdateRef = useRef(0)
  const mountedRef = useRef(true)
  const loadingRef = useRef(false)

  useEffect(() => {
    loadingRef.current = loading
  }, [loading])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      abortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    abortRef.current?.abort()
    abortRef.current = null
    loadingRef.current = false
    activeThreadIdRef.current = null
    newChatRequested.current = false
    pendingContinuationRef.current = null
    // A session switch must clear live data as well as select different disk keys.
    clearDocumentCache()
    deletedThreadsRef.current.clear()
    restoredThreadsRef.current.clear()
    historyLoadedFor.current = null
    clearedAtRef.current = 0
    profileRef.current = DEFAULT_PROFILE
    profileEdits.current += 1
    accountEpoch.current += 1
    // eslint-disable-next-line react-hooks/set-state-in-effect
    commitThreads([])
    setMessages([])
    setActiveThreadIdState(null)
    setStudentProfile(DEFAULT_PROFILE)
    setActiveCitations([])
    setInputText("")
    setErrorMessage(null)
    setLoading(false)
    setThinkingStep(undefined)
    if (storageScope === null) return
    try {
      const rawThreads = localStorage.getItem(STORAGE_KEY)
      if (rawThreads) {
        const parsed = (JSON.parse(rawThreads) as StoredThread[]).flatMap(restoreThread)
        const sorted = sortThreadsByRecency(parsed)
        const storedActiveId = localStorage.getItem(ACTIVE_THREAD_KEY)
        newChatRequested.current = storedActiveId === "" && sorted.length > 0
        const initialThread = newChatRequested.current ? undefined
          : sorted.find((thread) => thread.id === storedActiveId) ?? sorted[0]
        commitThreads(sorted)
        if (initialThread) {
          activeThreadIdRef.current = initialThread.id
          setActiveThreadIdState(initialThread.id)
          setMessages(initialThread.messages)
        }
      }
      const rawProfile = localStorage.getItem(PROFILE_KEY)
      if (rawProfile) {
        profileRef.current = { ...DEFAULT_PROFILE, ...(JSON.parse(rawProfile) as StudentProfile) }
        setStudentProfile(profileRef.current)
      }
    } catch {
      /* ignore corrupt storage */
    }
    setHydratedScope(storageScope)
  }, [storageScope, STORAGE_KEY, ACTIVE_THREAD_KEY, PROFILE_KEY, commitThreads, setActiveThreadIdState])

  useEffect(() => {
    // Never merge a response that belonged to the account we just left.
    if (!hasHydrated) return
    const email = session?.user?.email
    if (!email) return
    let cancelled = false
    let retryTimer: ReturnType<typeof setTimeout> | undefined
    let told = false
    const load = (attempt = 0) => {
      clearTimeout(retryTimer)
      const unsent = unsentDeletions(UNSENT_DELETIONS_KEY)
      if (unsent.length) {
        // The answer below may have been written before the account hears of these.
        unsent.forEach((id) => deletedThreadsRef.current.add(id))
        sendDeletions(email, { deletedIds: unsent })
          .then(() => changeUnsentDeletions(UNSENT_DELETIONS_KEY, { remove: unsent }))
          .catch(() => { /* Kept, and sent with the next load. */ })
      }
      apiFetch("/api/auth/history")
        .then(res => { if (!res.ok) throw new Error("History unavailable"); return res.json() })
        .then(data => {
          if (!cancelled && data.threads && Array.isArray(data.threads)) {
            const prev = threadsRef.current
            const map = new Map<string, StoredThread>()
            const activity = (t: StoredThread) =>
              t.updatedAt ?? threadUpdatedAt(t.messages, 0)
            // Deleted here or on another device.
            const gone = new Set<string>([...deletedThreadsRef.current, ...(data.deletedIds ?? [])])
            const clearedAt = Math.max(clearedAtRef.current, data.clearedAt ?? 0)
            const kept = (t: StoredThread) =>
              (!gone.has(t.id) || restoredThreadsRef.current.has(t.id)) && !(clearedAt && activity(t) <= clearedAt)
            for (const t of (data.threads as StoredThread[]).flatMap(restoreThread)) {
              if (kept(t)) map.set(t.id, t)
            }
            for (const t of prev) {
              if (!kept(t) && !(loadingRef.current && t.id === activeThreadIdRef.current)) continue
              const existing = map.get(t.id)
              if (!existing || activity(t) >= activity(existing)) {
                map.set(t.id, t)
              }
            }
            const merged = sortThreadsByRecency(Array.from(map.values()))

            const activeId = activeThreadIdRef.current
            if (!prev.length && !newChatRequested.current && merged[0]) {
              setActiveThreadIdState(merged[0].id)
              setMessages(merged[0].messages)
            } else if (activeId && !loadingRef.current) {
              // Only replace the open transcript when the merge actually
              // chose a newer copy. Never clobber while a reply is streaming.
              const active = merged.find((t) => t.id === activeId)
              const prevActive = prev.find((t) => t.id === activeId)
              if (
                active &&
                (!prevActive || activity(active) > activity(prevActive))
              ) {
                setMessages(active.messages)
              } else if (!active && prevActive) {
                // The open chat was deleted on another device.
                newChatRequested.current = !merged[0]
                setActiveThreadIdState(merged[0]?.id ?? null)
                setMessages(merged[0]?.messages ?? [])
                setActiveCitations([])
              }
            }

            commitThreads(merged)
            historyLoadedFor.current = email
            told = false
            // What was asked here while the account could not be reached. A running answer uploads itself.
            const saved = new Map((data.threads as StoredThread[]).map((t) => [t.id, t.updatedAt ?? 0]))
            const missing = merged.slice(0, MAX_SAVED_THREADS).some((t) => activity(t) > (saved.get(t.id) ?? -1))
            if (missing && !loadingRef.current) saveHistoryToServer(email, redactPersonalDataMessages(merged))
          }
        })
        .catch(() => {
          if (cancelled) return
          if (attempt < HISTORY_RETRY_MS.length) {
            retryTimer = setTimeout(() => load(attempt + 1), HISTORY_RETRY_MS[attempt])
          } else if (!told && historyLoadedFor.current !== email) {
            told = true
            toastRetry("Your saved chats could not be loaded. New chats stay on this device until then.", () => {
              told = false
              if (!cancelled) load()
            })
          }
        })
    }
    const stop = loadWhenShown(() => load())
    return () => {
      cancelled = true
      clearTimeout(retryTimer)
      stop()
    }
  }, [session?.user?.email, hasHydrated, storageScope, UNSENT_DELETIONS_KEY, commitThreads, setActiveThreadIdState])

  // The account's profile, so a name changed on one device shows on all of them.
  useEffect(() => {
    if (!hasHydrated || !hasAccount || !accountEmail) return
    let cancelled = false
    const stop = loadWhenShown(() => {
      const edits = profileEdits.current
      const outdated = () => cancelled || edits !== profileEdits.current
      void (async () => {
        let saved = await readProfile(accountEmail)
        if (outdated()) return
        if (!saved) {
          // Filled in here before profiles were kept on the account.
          const own = profileRef.current
          if (!own.name && !own.interests) return
          saved = await writeProfile(own, true, accountEmail)
          if (!saved || outdated()) return
        }
        commitProfile({
          ...saved,
          program: saved.program || profileRef.current.program,
          year: saved.year || profileRef.current.year,
        })
      })().catch(() => {}) // This device's copy stays.
    })
    return () => {
      cancelled = true
      stop()
    }
  }, [hasHydrated, hasAccount, storageScope, accountEmail, commitProfile])

  useEffect(() => {
    if (!hasHydrated) return
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(redactPersonalDataMessages(threads)))
    } catch {
      /* quota or unavailable */
    }
  }, [threads, hasHydrated, STORAGE_KEY])

  useEffect(() => {
    if (!hasHydrated) return
    try {
      localStorage.setItem(ACTIVE_THREAD_KEY, activeThreadId ?? "")
    } catch {
      /* unavailable */
    }
  }, [activeThreadId, hasHydrated, ACTIVE_THREAD_KEY])

  // Auto-fill Program/Year from the student's verified ERP identity
  // (department + currentYear, resolved server-side from their ERP id at
  // login — see server/api/identity_routes.py). Only fills fields the
  // student hasn't already set themselves, and only once per field, so an
  // edit they save is never silently overwritten on a later session.
  useEffect(() => {
    if (!hasHydrated) return
    const dept = session?.user?.department
    const year = session?.user?.currentYear
    const programLabel = dept ? DEPT_TO_PROGRAM_LABEL[dept] : undefined
    const yearLabel = typeof year === "number" ? ordinalYearLabel(year) : undefined
    if (!programLabel && !yearLabel) return

    const prev = profileRef.current
    const program = prev.program || programLabel || ""
    const filledYear = prev.year || yearLabel || ""
    if (program === prev.program && filledYear === prev.year) return
    // eslint-disable-next-line react-hooks/set-state-in-effect
    commitProfile({ ...prev, program, year: filledYear })
  }, [hasHydrated, session?.user?.department, session?.user?.currentYear, commitProfile])

  useEffect(() => {
    return () => {
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop())
        streamRef.current = null
      }
      if (animationFrameRef.current !== null) {
        cancelAnimationFrame(animationFrameRef.current)
        animationFrameRef.current = null
      }
      if (audioContextRef.current) {
        void audioContextRef.current.close().catch(() => {})
        audioContextRef.current = null
      }
      if (mediaRecorderRef.current && mediaRecorderRef.current.state === "recording") {
        mediaRecorderRef.current.stop()
      }
    }
  }, [])

  const persistMessages = useCallback(
    (threadId: string, next: ChatMessage[], title?: string) => {
      const updatedAt = threadUpdatedAt(next)
      commitThreads(
        sortThreadsByRecency(
          threadsRef.current.map((t) =>
            t.id === threadId
              ? { ...t, messages: next, title: title ?? t.title, updatedAt }
              : t,
          ),
        ),
      )
    },
    [commitThreads],
  )

  const syncThreadsToServer = useCallback(
    (next: StoredThread[]) => {
      const email = session?.user?.email
      // Before the saved chats are here, this list is not all there is. The load uploads it.
      if (!email || !hasHydrated || historyLoadedFor.current !== email) return
      saveHistoryToServer(email, redactPersonalDataMessages(next))
    },
    [session?.user?.email, hasHydrated],
  )

  const cancelCalendarAction = useCallback(() => {
    if (!activeThreadId || loadingRef.current || !messages.at(-1)?.calendar_action) return
    const next = [...messages.slice(0, -1), {
      ...messages[messages.length - 1], calendar_action: undefined,
      content: "Cancelled. Nothing was changed.",
    }]
    setMessages(next)
    persistMessages(activeThreadId, next)
    syncThreadsToServer(threadsRef.current)
  }, [activeThreadId, messages, persistMessages, syncThreadsToServer])

  const interrupt = useRef<(() => void) | null>(null)
  const stopGeneration = useCallback(() => {
    interrupt.current?.()
    interrupt.current = null
    abortRef.current?.abort()
    abortRef.current = null
    loadingRef.current = false
    setLoading(false)
    setThinkingStep(undefined)
  }, [])

  const setActiveThreadId = useCallback(
    (id: string) => {
      stopGeneration()
      setActiveThreadIdState(id)
      const thread = threadsRef.current.find((t) => t.id === id)
      setMessages(thread ? thread.messages : [])
      setActiveCitations([])
      setErrorMessage(null)
    },
    [setActiveThreadIdState, stopGeneration],
  )

  const startNewChat = useCallback(() => {
    newChatRequested.current = true
    stopGeneration()
    setActiveThreadIdState(null)
    setMessages([])
    setActiveCitations([])
    setErrorMessage(null)
    setInputText("")
  }, [setActiveThreadIdState, stopGeneration])

  const deleteThread = useCallback(
    (id: string) => {
      const removed = threadsRef.current.find((t) => t.id === id)
      if (!removed) return
      const wasOpen = id === activeThreadIdRef.current
      const next = threadsRef.current.filter((t) => t.id !== id)
      deletedThreadsRef.current.add(id)
      restoredThreadsRef.current.delete(id)
      commitThreads(next)
      if (wasOpen) {
        if (next[0]) setActiveThreadId(next[0].id)
        else startNewChat()
      }
      const pending = pendingContinuationRef.current
      if (pending && (pending.fromId === id || pending.toId === id)) pendingContinuationRef.current = null
      // Keep network side-effects outside React state updaters (StrictMode safe).
      syncThreadsToServer(next)
      const epoch = accountEpoch.current
      if (accountEmail) {
        changeUnsentDeletions(UNSENT_DELETIONS_KEY, { add: [id] })
        sendDeletions(accountEmail, { deletedIds: [id] })
          .then(() => changeUnsentDeletions(UNSENT_DELETIONS_KEY, { remove: [id] }))
          .catch((error) => {
            if (error instanceof AccountChangedError || accountEpoch.current !== epoch) return
            if (unsentDeletions(UNSENT_DELETIONS_KEY).includes(id)) {
              toastError("The chat is deleted on this device only for now. AURA will delete it from your account when it can be reached.")
            }
          })
      }
      // Not held back for the undo: what AURA remembers of the chat has to go
      // even if this tab closes now. A restored chat is remembered again as it goes on.
      forgetThreadMemory(id, accountEmail)
      toastUndo("Chat deleted", () => {
        // Emptied on an account switch, so a chat can't land in someone else's list.
        if (accountEpoch.current !== epoch || !deletedThreadsRef.current.delete(id)) return
        restoredThreadsRef.current.add(id)
        changeUnsentDeletions(UNSENT_DELETIONS_KEY, { remove: [id] })
        const restored = sortThreadsByRecency([...threadsRef.current, removed])
        commitThreads(restored)
        // The account takes the chat only once it no longer counts as deleted.
        if (accountEmail) sendDeletions(accountEmail, { restoredIds: [id] }).then(() => {
          if (accountEpoch.current === epoch) syncThreadsToServer(threadsRef.current)
        }).catch(() => {})
        else syncThreadsToServer(restored)
        // Leave them where they are if they have moved on to something new.
        if (wasOpen && !loadingRef.current) setActiveThreadId(id)
      })
    },
    [commitThreads, setActiveThreadId, startNewChat, syncThreadsToServer, accountEmail, UNSENT_DELETIONS_KEY],
  )

  /** Deletes every chat, here and on the person's other devices. Throws, with nothing deleted, if the server can't. */
  const deleteAllThreads = useCallback(async () => {
    const ids = threadsRef.current.map((t) => t.id)
    const clearedAt = Date.now()
    const epoch = accountEpoch.current
    // The moment also covers chats that only another device has.
    if (hasAccount) {
      if (!accountEmail) throw new Error("Account unavailable")
      await sendDeletions(accountEmail, { deletedIds: ids.slice(0, 500), clearedAt })
    }
    if (accountEpoch.current !== epoch) throw new AccountChangedError()
    clearedAtRef.current = clearedAt
    // Emptied, so the Undo of an earlier deletion can't bring that chat back.
    deletedThreadsRef.current = new Set(ids)
    restoredThreadsRef.current.clear()
    pendingContinuationRef.current = null
    startNewChat()
    commitThreads([])
    if (!hasAccount) return
    const forget = async () => {
      const res = await apiFetch("/api/memory?all=1", { method: "DELETE", headers: expectedAccountHeaders(accountEmail) })
      if (res.status === 409) throw new AccountChangedError()
      if (!res.ok) throw new Error("Memory not cleared")
    }
    await forget()
      .catch((error) => {
        if (error instanceof AccountChangedError) throw error
        return new Promise((resolve) => setTimeout(resolve, 1200)).then(forget)
      })
      .catch((error) => {
        if (error instanceof AccountChangedError) throw error
        if (accountEpoch.current === epoch) {
          toastError("Your chats were deleted, but what AURA remembers from them couldn't be cleared. Please try again.")
        }
      })
  }, [commitThreads, startNewChat, hasAccount, accountEmail])

  /** Throws if the account could not take it, so nobody thinks their other devices have it. */
  const saveProfile = useCallback(async (p: StudentProfile) => {
    if (!hasHydrated) return
    if (hasAccount && !accountEmail) throw new Error("Account unavailable")
    const epoch = accountEpoch.current
    const edit = ++profileEdits.current
    const saved = hasAccount ? await writeProfile(p, false, accountEmail) : p
    if (accountEpoch.current !== epoch) throw new AccountChangedError()
    if (profileEdits.current !== edit) return
    // An older read started during the write must not overwrite its result.
    profileEdits.current += 1
    commitProfile(saved ?? p)
  }, [hasHydrated, hasAccount, accountEmail, commitProfile])

  const handleSendMessage = useCallback(
    async (text: string, options?: { regenerate?: boolean; calendarAction?: CalendarPlanDecision }) => {
      if (!hasHydrated) return
      const trimmed = text.trim()
      if (!trimmed || loadingRef.current) return

      abortRef.current?.abort()
      const controller = new AbortController()
      abortRef.current = controller

      loadingRef.current = true
      setLoading(true)
      setThinkingStep("Thinking…")
      setErrorMessage(null)
      setActiveCitations([])
      if (!options?.regenerate && !options?.calendarAction) {
        setInputText("")
      }

      // If the previous turn hard-overflowed, continue in the fresh thread we
      // forked for it. Deferred to now (not at fork time) so the answer the user
      // just read stayed on screen; use locals, not state, to dodge stale
      // closures within this tick.
      const pending = pendingContinuationRef.current
      let threadId = activeThreadId
      let priorMessages = messages
      if (pending && activeThreadId === pending.fromId) {
        pendingContinuationRef.current = null
        threadId = pending.toId
        priorMessages = []
        setActiveThreadIdState(pending.toId)
        setActiveCitations([])
      }

      const userMsg: ChatMessage = {
        role: "user",
        content: trimmed,
        timestamp: Date.now(),
        ...(options?.calendarAction ? { calendar_decision: options.calendarAction } : {}),
      }

      // Regenerate: transcript already ends at the last user turn — do not
      // append a duplicate user message. History sent to the backend must
      // exclude that current user turn (same as a normal send).
      // Strip trailing assistant turns first: handleRegenerate calls setState
      // then send in the same tick, so `messages` here can still include the
      // old reply (stale closure).
      let baseMessages: ChatMessage[]
      if (options?.regenerate) {
        if (!threadId) {
          loadingRef.current = false
          setLoading(false)
          setThinkingStep(undefined)
          return
        }
        let transcript = priorMessages
        while (
          transcript.length > 0 &&
          transcript[transcript.length - 1]?.role === "assistant"
        ) {
          transcript = transcript.slice(0, -1)
        }
        const last = transcript[transcript.length - 1]
        if (last?.role === "user" && last.content.trim() === trimmed) {
          baseMessages = transcript.map((message, index) =>
            index === transcript.length - 1 ? { ...message, is_error: undefined } : message,
          )
          priorMessages = transcript.slice(0, -1)
        } else {
          baseMessages = [...transcript, userMsg]
          priorMessages = transcript
        }
      } else {
        baseMessages = [...priorMessages, userMsg]
        if (!threadId) {
          threadId = uid()
          const newThread: StoredThread = {
            id: threadId,
            title: deriveTitle(trimmed),
            messages: [userMsg],
            updatedAt: userMsg.timestamp,
          }
          commitThreads(sortThreadsByRecency([newThread, ...threadsRef.current]))
          setActiveThreadIdState(threadId)
        }
        baseMessages = [...priorMessages, userMsg]
        persistMessages(
          threadId,
          baseMessages,
          deriveTitle(priorMessages.find((message) => message.role === "user")?.content ?? trimmed),
        )
      }

      // The committed transcript remains intact until a replacement succeeds.
      const previous = messages.at(-1)
      const restorePrevious = () => {
        if (!options?.regenerate || previous?.role !== "assistant" || previous.is_error) return false
        setMessages(messages)
        return true
      }
      let partial = ""
      const keepInterrupted = () => {
        if (controller.signal.aborted || restorePrevious()) return
        // Personal classification can arrive after the last token. Never persist
        // unclassified text outside this in-memory session.
        const next: ChatMessage[] = partial.trim()
          ? [...baseMessages, { role: "assistant", content: partial, is_error: true, is_personal_data: true }]
          : baseMessages.map((m, i) => i === baseMessages.length - 1 ? { ...m, is_error: true } : m)
        setMessages(next)
        if (threadId) persistMessages(threadId, next)
      }
      interrupt.current = keepInterrupted
      setMessages(baseMessages)

      // Rolling memory: send the running summary plus every turn after it. The
      // start must never move past priorSummaryCount — a turn skipped here is in
      // neither the summary nor the tail, so it disappears from the model's
      // context with no user-visible signal. The backend compacts an over-long
      // tail itself (ConversationMemory.prepare folds once the span passes
      // AURA_MAX_TAIL_TURNS, well under the API's 20-turn history cap) and
      // reports foldedTurns so this pointer advances on the next request.
      const activeThread = threadsRef.current.find((t) => t.id === threadId)
      const priorSummaryCount = activeThread?.summaryTurnCount ?? 0
      const threadSummary = activeThread?.summary
      const tailStart = computeHistoryTailStart(priorSummaryCount, priorMessages.length)
      const tail = priorMessages.slice(tailStart)
      const backendHistory = prepareBackendHistory(tail, trimmed)

      try {
        const send = () => apiFetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json", ...expectedAccountHeaders(accountEmail) },
          body: JSON.stringify({
            question: trimmed,
            history: backendHistory.history,
            summary: threadSummary,
            threadId,
            studentProfile: toBackendProfile(studentProfile),
            ...(options?.calendarAction ? { calendarAction: options.calendarAction } : {}),
          }),
          signal: controller.signal,
        })

        // The server holds a question for a few seconds when every slot is
        // taken, then turns it away before doing any work on it. Keep the
        // student in the queue by sending it again.
        let response = await send()
        for (let attempt = 0; attempt < QUEUE_RETRIES && !response.ok; attempt++) {
          const shed = await readShedSignal(response.clone())
          if (!shed || shed.retryAfterSeconds > MAX_QUEUE_WAIT_SECONDS) break
          if (controller.signal.aborted || !mountedRef.current) return
          setThinkingStep(QUEUE_STATUS)
          // Spread the retries out so waiting students don't all return at once.
          await waitFor(shed.retryAfterSeconds * (0.75 + Math.random() / 2), controller.signal)
          if (controller.signal.aborted || !mountedRef.current) return
          response = await send()
        }

        if (controller.signal.aborted || !mountedRef.current) return

        if (!response.ok || !response.body) {
          // A capacity shed (edge 429 EDGE_OVERLOADED / backend 503
          // ADMISSION_OVERLOADED) is retryable and says nothing about how many
          // questions the user has left — it must not touch the quota counter.
          const shed = response.ok ? null : await readShedSignal(response.clone())
          if (shed) {
            throw shedErrorFor(shed)
          }
          if (response.status === 429) {
            // Genuine quota exhaustion (capacity sheds were handled above).
            // Every account has a daily limit now, so pin the counter for
            // signed-in users too. The backend's own explanation (which says
            // how to raise the limit) is shown when it is safe to display.
            if (response.headers.get("X-Quota-Scope") !== "platform") setRemainingQuotaState(0)
            const explanation = quotaExplanation(await response.text().catch(() => ""))
            throw AppError.fromHttpStatus(429, explanation)
          }
          throw await appErrorFromResponse(response)
        }

        let assistantText = ""
        let answerProvider: ChatMessage["answer_provider"]
        let citations: Citation[] = []
        let isPersonalData = false
        let calendarAction: CalendarActionData | undefined
        let hasStructuredCalendarAction = false
        let newSummary: string | undefined
        let foldedTurns = 0
        let continuationSummary: string | undefined
        let streamErrorCode: string | undefined
        let streamErrorAction: "add_api_key" | "sign_in" | undefined
        let streamLimitType: "token_limit" | "key_limit" | "auth_rejected" | undefined
        let streamErrorMessage: string | null = null
        const assistantMsg: ChatMessage = {
          role: "assistant",
          content: "",
          timestamp: Date.now(),
        }
        setMessages([...baseMessages, assistantMsg])

        for await (const chunk of parseSSEStream(response, controller.signal)) {
          if (controller.signal.aborted || !mountedRef.current) return
          if (chunk.type === "text-delta" && typeof chunk.delta === "string") {
            setThinkingStep(undefined)
            assistantText += chunk.delta
            if (!hasStructuredCalendarAction) {
              const syncAction = toCalendarSyncAction(assistantText)
              if (syncAction) {
                calendarAction = syncAction
                if (syncAction.type === "timetable_sync") {
                  assistantText = "Syncing your timetable with Google Calendar."
                }
              }
            }
            partial = assistantText
            setMessages((prev) => {
              const next = [...prev]
              next[next.length - 1] = {
                ...assistantMsg,
                content: assistantText,
                calendar_action: calendarAction,
              }
              return next
            })
          } else if (chunk.type === "answer-provider" && isAnswerProvider(chunk.provider)) {
            answerProvider = chunk.provider
          } else if (chunk.type === "citations" && Array.isArray(chunk.citations)) {
            citations = chunk.citations as Citation[]
            setActiveCitations(citations)
          } else if (chunk.type === "personal-data-flag") {
            isPersonalData = true
          } else if (chunk.type === "timetable-changed") {
            // A timetable-mutating tool (update_my_timetable,
            // undo_timetable_change, set_my_cohort,
            // save_my_elective_selections) actually applied this turn.
            // Dashboard cards listen for this instead of waiting on the
            // window-focus refetch in use-timetable.ts, so an edit made in
            // the chat panel shows up immediately without switching tabs.
            if (typeof window !== "undefined") {
              window.dispatchEvent(new Event("aura:timetable-changed"))
            }
          } else if (chunk.type === "summary-update" && typeof chunk.summary === "string") {
            // Backend compacted older turns into the running summary this turn.
            newSummary = chunk.summary
            foldedTurns = typeof chunk.foldedTurns === "number" ? chunk.foldedTurns : 0
          } else if (chunk.type === "thread-continuation" && typeof chunk.summary === "string") {
            // Hard overflow — the summary itself is full; continue in a new thread.
            continuationSummary = chunk.summary
          } else if (chunk.type === "quota" && typeof chunk.remaining === "number") {
            syncQuotaFromServer(
              chunk.remaining,
              typeof chunk.limit === "number" ? chunk.limit : undefined,
              typeof chunk.ownKey === "boolean" ? chunk.ownKey : undefined,
            )
          } else if (chunk.type === "error") {
            if (chunk.code === "STREAM_INTERRUPTED") throw AppError.network()
            if (chunk.code === "STREAM_TIMEOUT") {
              throw new AppError({ code: ErrorCode.BACKEND_UNAVAILABLE, message: "The reply took too long. Please try again." })
            }
            streamErrorCode = typeof chunk.code === "string" ? chunk.code : "RAG_PIPELINE_ERROR"
            streamLimitType =
              chunk.limitType === "token_limit" ||
              chunk.limitType === "key_limit" ||
              chunk.limitType === "auth_rejected"
                ? chunk.limitType
                : undefined
            streamErrorAction =
              streamLimitType !== "token_limit" &&
              (chunk.action === "add_api_key" || chunk.action === "sign_in")
                ? chunk.action
                : undefined
            const customReason =
              typeof chunk.reason === "string" && chunk.reason.trim() ? chunk.reason.trim() : null
            streamErrorMessage =
              customReason ??
              (streamErrorCode === "AURA-CTX-001"
                ? "This conversation is too long. Try a shorter question or start a new chat."
                : STREAM_ERROR_FALLBACK)
          } else if (chunk.type === "key-notice") {
            if (chunk.action === "add_api_key" || chunk.action === "sign_in") {
              streamErrorAction = chunk.action
            }
            if (
              chunk.limitType === "key_limit" ||
              chunk.limitType === "auth_rejected"
            ) {
              streamLimitType = chunk.limitType
            }
          } else if (chunk.type === "profile-update" && chunk.profile && chunk.profile.name) {
            profileEdits.current += 1
            commitProfile({ ...profileRef.current, name: chunk.profile.name })
            if (accountEmail) writeProfile(profileRef.current, false, accountEmail).catch(() => {})
          } else if (chunk.type === "calendar-status") {
            const nextStep = resolveCalendarStatusLabel(chunk as Record<string, unknown>)
            if (nextStep) {
              setThinkingStep(nextStep)
            }
            const phase = typeof chunk.phase === "string" ? chunk.phase.toLowerCase() : ""
            if (
              typeof window !== "undefined" &&
              [
                "goal_created",
                "goal_progress_updated",
                "replanning",
                "recommendation_ready",
                "approval_required",
                "action_completed",
                "verification_completed",
              ].includes(phase)
            ) {
              window.dispatchEvent(new Event("aura:calendar-goals-changed"))
            }
            if (
              typeof window !== "undefined" &&
              [
                "booking_proposed",
                "booking_confirmed",
                "booking_rescheduled",
                "booking_cancelled",
                "action_completed",
                "verification_completed",
              ].includes(phase)
            ) {
              window.dispatchEvent(new Event("aura:calendar-bookings-changed"))
            }
          } else if (
            chunk.type === "calendar-action" &&
            chunk.action !== null &&
            typeof chunk.action === "object"
          ) {
            // Backend M3 (Dhruvam) owns the calendar tool logic.
            // Structured backend calendar-action takes strict precedence over text regex fallback.
            hasStructuredCalendarAction = true
            calendarAction = chunk.action as CalendarActionData
            if (
              calendarAction.phase &&
              calendarAction.phase !== "executing" &&
              calendarAction.phase !== "verifying"
            ) {
              setThinkingStep(undefined)
            }
            if (
              typeof window !== "undefined" &&
              (calendarAction.goal_id || (calendarAction.recommendations && calendarAction.recommendations.length > 0))
            ) {
              window.dispatchEvent(new Event("aura:calendar-goals-changed"))
            }
            if (
              typeof window !== "undefined" &&
              (calendarAction.booking_id ||
                calendarAction.type === "booking" ||
                calendarAction.type === "appointment_booking" ||
                calendarAction.type === "group_meeting")
            ) {
              window.dispatchEvent(new Event("aura:calendar-bookings-changed"))
            }
            partial = assistantText
            setMessages((prev) => {
              const next = [...prev]
              next[next.length - 1] = {
                ...assistantMsg,
                content: assistantText,
                calendar_action: calendarAction,
              }
              return next
            })
          }
        }

        if (controller.signal.aborted || !mountedRef.current) return

        // Persist a completed compaction even if the answer itself fails.
        if (newSummary !== undefined) {
          const summary = newSummary
          const summaryTurnCount = tailStart + foldedSourceCount(backendHistory.sourceIndices, foldedTurns)
          commitThreads(threadsRef.current.map((thread) =>
            thread.id === threadId ? { ...thread, summary, summaryTurnCount } : thread,
          ))
        }

        // Empty reply or mid-stream failure with no usable text — roll back the
        // blank assistant bubble and surface a clear, actionable error.
        if (!assistantText.trim() && !calendarAction) {
          const msg = streamErrorMessage ?? STREAM_ERROR_FALLBACK
          setErrorMessage(msg)
          toastError(msg)
          if (restorePrevious()) return
          const failedMessages = baseMessages.map((message, index) =>
            index === baseMessages.length - 1 ? { ...message, is_error: true } : message,
          )
          setMessages(failedMessages)
          persistMessages(threadId, failedMessages)
          return
        }

        // Legitimate abstentions (RETRIEVAL_EMPTY) are valid answers, not pipeline errors.
        const isHardError = Boolean(streamErrorCode && streamErrorCode !== "RETRIEVAL_EMPTY")
        if (isHardError && restorePrevious()) {
          toastError(streamErrorMessage ?? STREAM_ERROR_FALLBACK)
          return
        }
        const finalMessages: ChatMessage[] = [
          ...baseMessages,
          {
            ...assistantMsg,
            content: assistantText,
            answer_provider: isHardError ? undefined : answerProvider,
            is_personal_data: isPersonalData || isHardError || undefined,
            is_error: isHardError || undefined,
            error_code: isHardError ? streamErrorCode : undefined,
            error_action: streamErrorAction,
            limit_type: streamLimitType,
            calendar_action: calendarAction,
            citations,
          },
        ]
        setMessages(finalMessages)
        const updatedAt = threadUpdatedAt(finalMessages)
        const latestThreads = threadsRef.current
        const baseExists = latestThreads.some((t) => t.id === threadId)
        let nextThreads = sortThreadsByRecency(
          baseExists
            ? latestThreads.map((t) =>
                t.id === threadId
                  ? {
                      ...t,
                      messages: finalMessages,
                      title: deriveTitle(priorMessages.find((message) => message.role === "user")?.content ?? trimmed),
                      updatedAt,
                      ...(newSummary !== undefined
                        ? {
                            summary: newSummary,
                            summaryTurnCount:
                              tailStart + foldedSourceCount(backendHistory.sourceIndices, foldedTurns),
                          }
                        : {}),
                    }
                  : t,
              )
            : [
                {
                  id: threadId,
                  title: deriveTitle(trimmed),
                  messages: finalMessages,
                  updatedAt,
                  ...(newSummary !== undefined
                    ? {
                        summary: newSummary,
                        summaryTurnCount:
                          tailStart + foldedSourceCount(backendHistory.sourceIndices, foldedTurns),
                      }
                    : {}),
                },
                ...latestThreads,
              ],
        )

        if (continuationSummary) {
          const contId = uid()
          const carriedSummary = newSummary ?? continuationSummary
          const contThread: StoredThread = {
            id: contId,
            title: `${activeThread?.title ?? deriveTitle(trimmed)} (cont.)`,
            messages: [],
            summary: carriedSummary,
            summaryTurnCount: 0,
            continuedFromId: threadId,
            updatedAt: Date.now(),
          }
          nextThreads = sortThreadsByRecency([contThread, ...nextThreads])
          pendingContinuationRef.current = { fromId: threadId, toId: contId }
          toastSuccess(
            "This chat is getting long — I'll continue in a new thread and keep the summary.",
          )
        }

        commitThreads(nextThreads)
        if (session?.user?.email) {
          syncThreadsToServer(nextThreads)
        }
      } catch (err) {
        if (controller.signal.aborted || !mountedRef.current) return
        const connectionLost = (err instanceof AppError && err.code === ErrorCode.NETWORK)
          || isAbortError(err) || (err instanceof Error && /network error|networkerror|failed to fetch|load failed|connection reset|terminated/i.test(err.message))
        const msg = connectionLost
          ? (navigator.onLine === false
              ? "You’re offline. Reconnect before trying again."
              : "The connection was interrupted. Check whether any requested change was saved before retrying.")
          : getUserMessage(err)
        setErrorMessage(msg)
        toastError(msg)
        keepInterrupted()
      } finally {
        if (abortRef.current === controller) { abortRef.current = null; interrupt.current = null }
        if (mountedRef.current && !controller.signal.aborted) {
          loadingRef.current = false
          setLoading(false)
          setThinkingStep(undefined)
        }
      }
    },
    [activeThreadId, messages, persistMessages, studentProfile, session, syncQuotaFromServer, syncThreadsToServer, hasHydrated, hasAccount, accountEmail, commitProfile, commitThreads, setActiveThreadIdState],
  )

  const handleClearChat = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    loadingRef.current = false
    setLoading(false)
    setThinkingStep(undefined)
    const activeThreadId = activeThreadIdRef.current
    const cleared = threadsRef.current.find((t) => t.id === activeThreadId)
    if (cleared && activeThreadId) {
      const next = sortThreadsByRecency(
        threadsRef.current.map((t) =>
          t.id === activeThreadId
            ? {
                ...t,
                messages: [],
                summary: undefined,
                summaryTurnCount: undefined,
                continuedFromId: undefined,
                updatedAt: Date.now(),
              }
            : t,
        ),
      )
      commitThreads(next)
      syncThreadsToServer(next)
      forgetThreadMemory(activeThreadId, accountEmail)
      const epoch = accountEpoch.current
      toastUndo("Chat cleared", async () => {
        // A reply being written would save over what is put back.
        while (loadingRef.current) await new Promise((resolve) => setTimeout(resolve, 250))
        if (accountEpoch.current !== epoch) return
        const current = threadsRef.current.find((t) => t.id === activeThreadId)
        if (!current) return
        // Anything asked since the clear stays, after what came before it.
        const messages = [...cleared.messages, ...current.messages]
        const restored = sortThreadsByRecency(
          threadsRef.current.map((t) => (t === current ? { ...cleared, messages, updatedAt: Date.now() } : t)),
        )
        commitThreads(restored)
        syncThreadsToServer(restored)
        if (activeThreadIdRef.current === activeThreadId) setMessages(messages)
      })
    }
    setMessages([])
    setActiveCitations([])
    setErrorMessage(null)
    pendingContinuationRef.current = null
  }, [commitThreads, syncThreadsToServer, accountEmail])

  /** Re-ask the last user turn without duplicating it in history. */
  const handleRegenerate = useCallback(() => {
    if (loading) return
    let lastUserIdx = -1
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i]?.role === "user") {
        lastUserIdx = i
        break
      }
    }
    if (lastUserIdx < 0) return
    const lastUser = messages[lastUserIdx]
    if (!lastUser?.content.trim()) return

    void handleSendMessage(lastUser.content, {
      regenerate: true,
      ...(lastUser.calendar_decision ? { calendarAction: lastUser.calendar_decision } : {}),
    })
  }, [loading, messages, handleSendMessage])

  const lastUserMessage = messages.findLast((m) => m.role === "user")?.content ?? null

  // Stable identity unless threads actually change — consumers (Sidebar) can
  // skip re-renders instead of receiving a fresh array every hook render.
  const threadSummaries = useMemo(
    () =>
      threads.map(({ id, title, messages, updatedAt }) => ({
        id,
        title,
        updatedAt: updatedAt ?? threadUpdatedAt(messages, 0),
      })),
    [threads],
  )

  // True when the active thread was auto-forked on context overflow — drives the
  // "Continued from previous conversation" divider in MessageList.
  const activeThreadIsContinuation = useMemo(
    () => Boolean(threads.find((t) => t.id === activeThreadId)?.continuedFromId),
    [threads, activeThreadId],
  )

  const transcribeAudio = useCallback(
    async (blob: Blob) => {
      setIsTranscribing(true)
      try {
        const form = new FormData()
        form.append("audio", blob, recordingName(blob.type))
        const res = await apiFetch("/api/speech", { method: "POST", body: form })
        if (!res.ok) {
          const err = await appErrorFromResponse(res)
          setErrorMessage(err.message)
          toastAppError(err)
          return
        }
        const data = (await res.json()) as { text?: string }
        const transcript = data.text
        if (transcript) {
          setInputText((prev) => (prev ? `${prev} ${transcript}` : transcript))
        } else {
          const msg = "Could not transcribe audio. Please try again."
          setErrorMessage(msg)
          toastError(msg)
        }
      } catch (err) {
        if (isAbortError(err)) return
        const msg = getUserMessage(err, "Could not transcribe audio. Please try again.")
        setErrorMessage(msg)
        toastAppError(err, msg)
      } finally {
        setIsTranscribing(false)
      }
    },
    [],
  )

  const handleMicClick = useCallback(async () => {
    if (isRecording) {
      mediaRecorderRef.current?.stop()
      setIsRecording(false)
      return
    }
    try {
      let detectedMimeType = ""
      if (typeof MediaRecorder !== "undefined") {
        for (const type of RECORDING_TYPES) {
          if (MediaRecorder.isTypeSupported(type)) {
            detectedMimeType = type
            break
          }
        }
      }

      if (!detectedMimeType) {
        const msg = "Audio recording is not supported in this browser."
        setErrorMessage(msg)
        toastError(msg)
        return
      }

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      streamRef.current = stream
      const recorder = new MediaRecorder(stream, { mimeType: detectedMimeType })
      audioChunksRef.current = []
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data)
      }

      // Initialize AudioContext for Silence Detection & Volume Visualizer
      type WindowWithWebkitAudio = Window & {
        webkitAudioContext?: typeof AudioContext
      }
      const AudioCtxClass =
        typeof window !== "undefined"
          ? window.AudioContext || (window as WindowWithWebkitAudio).webkitAudioContext
          : null
      if (AudioCtxClass) {
        try {
          const audioCtx = new AudioCtxClass()
          const source = audioCtx.createMediaStreamSource(stream)
          const analyser = audioCtx.createAnalyser()
          analyser.fftSize = 256
          source.connect(analyser)
          audioContextRef.current = audioCtx

          const bufferLength = analyser.frequencyBinCount
          const dataArray = new Uint8Array(bufferLength)

          let silentSince: number | null = null
          const SILENCE_THRESHOLD_DB = 10 // DB threshold for detecting silence
          const SILENCE_DURATION_MS = 1800 // Auto-stop after 1.8 seconds of silence

          const checkSilence = () => {
            if (!analyser) return
            analyser.getByteFrequencyData(dataArray)

            let sum = 0
            for (let i = 0; i < bufferLength; i++) {
              sum += dataArray[i]
            }
            const avgVol = sum / bufferLength

            const normalizedVol = Math.min(avgVol / 120, 1)
            const now = performance.now()
            if (now - lastVolumeUpdateRef.current >= 80) {
              lastVolumeUpdateRef.current = now
              setRecordingVolume(normalizedVol)
            }

            if (avgVol < SILENCE_THRESHOLD_DB) {
              if (silentSince === null) {
                silentSince = Date.now()
              } else if (Date.now() - silentSince > SILENCE_DURATION_MS) {
                // Silence threshold exceeded, auto-stop recording
                if (mediaRecorderRef.current && mediaRecorderRef.current.state === "recording") {
                  mediaRecorderRef.current.stop()
                  setIsRecording(false)
                  return
                }
              }
            } else {
              silentSince = null
            }

            animationFrameRef.current = requestAnimationFrame(checkSilence)
          }

          animationFrameRef.current = requestAnimationFrame(checkSilence)
        } catch {
          /* Fallback gracefully if AudioContext initialization fails */
        }
      }

      const recordingLimit = setTimeout(() => {
        if (recorder.state === "recording") {
          setIsRecording(false)
          recorder.stop()
        }
      }, 120_000)
      recorder.onstop = () => {
        clearTimeout(recordingLimit)
        stream.getTracks().forEach((t) => t.stop())
        streamRef.current = null
        if (animationFrameRef.current !== null) {
          cancelAnimationFrame(animationFrameRef.current)
          animationFrameRef.current = null
        }
        if (audioContextRef.current) {
          void audioContextRef.current.close().catch(() => {})
          audioContextRef.current = null
        }
        setRecordingVolume(0)

        const blob = new Blob(audioChunksRef.current, { type: detectedMimeType })
        void transcribeAudio(blob)
      }
      mediaRecorderRef.current = recorder
      recorder.start()
      setIsRecording(true)
    } catch {
      const msg = "Microphone access was denied."
      setErrorMessage(msg)
      toastError(msg)
    }
  }, [isRecording, transcribeAudio])

  return {
    messages: hasHydrated ? messages : [],
    inputText: hasHydrated ? inputText : "",
    setInputText,
    loading,
    thinkingStep,
    isRecording,
    isTranscribing,
    recordingVolume,
    errorMessage,
    setErrorMessage,
    activeCitations: hasHydrated ? activeCitations : [],
    remainingQuota,
    quotaHasOwnKey,
    campusPulseEnabled,
    threads: hasHydrated ? threadSummaries : [],
    activeThreadIsContinuation,
    activeThreadId: hasHydrated ? activeThreadId : null,
    setActiveThreadId,
    startNewChat,
    storageScope,
    deleteThread,
    deleteAllThreads,
    studentProfile: hasHydrated ? studentProfile : DEFAULT_PROFILE,
    saveProfile,
    handleMicClick,
    handleSendMessage,
    handleRegenerate,
    handleClearChat,
    stopGeneration,
    cancelCalendarAction,
    lastUserMessage: hasHydrated ? lastUserMessage : "",
    hasHydrated,
  }
}
