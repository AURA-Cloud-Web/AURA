"use client"

import { useEffect, useRef, useState } from "react"
import {
  Check,
  Copy,
  RotateCcw,
  ThumbsDown,
  ThumbsUp,
  FileText,
  KeyRound,
  Lock,
  CalendarCheck,
} from "lucide-react"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import type { ChatMessage, Citation, CalendarActionData, CalendarPlanDecision } from "@/lib/chat-types"
import { BrandMark } from "@/components/ui/brand-mark"
import { MarkdownContent } from "@/components/ui/markdown-content"
import { useDocumentViewer } from "@/hooks/use-document-viewer"
import type { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { TimetableSyncCard } from "./TimetableSyncCard"
import { TimetableSyncConfirmationCard } from "./TimetableSyncConfirmationCard"
import { CalendarConfirmationCard } from "./CalendarConfirmationCard"
import { CalendarPlanCard } from "./CalendarPlanCard"
import { BookingConfirmationCard } from "./BookingConfirmationCard"

interface MessageProps {
  message: ChatMessage
  citations?: Citation[]
  onRegenerate?: () => void
  isStreaming?: boolean
  showActions?: boolean
  onCalendarSyncConfirm?: () => void
  onCalendarPlanDecision?: (decision: CalendarPlanDecision) => void
  onBookingPrompt?: (text: string) => void
  calendarSync?: ReturnType<typeof useGoogleCalendarSync>
  activeTimetableSync?: boolean
}

export function Message({
  message,
  citations,
  onRegenerate,
  isStreaming = false,
  showActions = false,
  onCalendarSyncConfirm,
  onCalendarPlanDecision,
  onBookingPrompt,
  calendarSync,
  activeTimetableSync = false,
}: MessageProps) {
  const [copied, setCopied] = useState(false)
  const [feedback, setFeedback] = useState<"up" | "down" | null>(null)
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const { openDocument, prefetchDocument } = useDocumentViewer()

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
    }
  }, [])

  const getAuthBadge = (auth?: string[], visibility?: string) => {
    if (visibility) {
      const isFaculty = visibility.toLowerCase().includes("faculty")
      return (
        <span
          className={cn(
            "rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider",
            isFaculty
              ? "border-indigo-200 bg-indigo-50 text-indigo-700"
              : "border-blue-200 bg-blue-50 text-[#1d4ed8]",
          )}
        >
          {visibility}
        </span>
      )
    }

    if (auth && auth.length > 0) {
      if (auth.includes("faculty")) {
        return (
          <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-indigo-700">
            Faculty-only
          </span>
        )
      }
      if (auth.includes("student_ug") || auth.includes("ug")) {
        return (
          <span className="rounded-full border border-blue-200 bg-blue-50 px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-[#1d4ed8]">
            UG student
          </span>
        )
      }
      if (auth.includes("student_pg") || auth.includes("pg")) {
        return (
          <span className="rounded-full border border-teal-200 bg-teal-50 px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-teal-700">
            PG student
          </span>
        )
      }
      return (
        <span className="rounded-full border border-[#dce6f7] bg-[#f4f8ff] px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-[#475d85]">
          {auth[0]}
        </span>
      )
    }
    return null
  }

  if (message.role === "user") {
    return (
      <div className="msg-enter flex justify-end">
        <div className="max-w-[min(78%,42rem)] 2xl:max-w-[min(75%,54rem)] rounded-[20px] rounded-br-md bg-[#1d4ed8] px-4 py-2.5 text-[15px] leading-relaxed text-white shadow-[0_4px_14px_-6px_rgba(29,78,216,0.45)]">
          {message.content}
        </div>
      </div>
    )
  }

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(message.content)
      setCopied(true)
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
      copyTimerRef.current = setTimeout(() => setCopied(false), 1600)
    } catch {
      toast.error("Could not copy message")
    }
  }

  const handleFeedback = (value: "up" | "down") => {
    setFeedback((prev) => (prev === value ? null : value))
    toast.success("Thanks for the feedback")
  }

  const isTokenLimit = message.limit_type === "token_limit" || message.error_code === "AURA-CTX-001"
  const keyAction = !isTokenLimit ? message.error_action : undefined
  const retryable = Boolean(
    !isTokenLimit &&
    message.limit_type !== "auth_rejected" &&
    message.error_code &&
    ["RAG_PIPELINE_ERROR", "VLLM_TIMEOUT", "REQUEST_DEADLINE", "MODEL_BUDGET_EXCEEDED"].includes(
      message.error_code,
    ),
  )

  return (
    <div className="msg-enter group flex items-start gap-3">
      <BrandMark
        className="mt-0.5 size-8 transition-transform duration-300 group-hover:scale-[1.03]"
        isActive={isStreaming}
      />
      <div className="min-w-0 flex-1">
        {message.is_personal_data && (
          <div className="mb-2 inline-flex select-none items-center gap-1.5 rounded-lg border border-blue-200 bg-[#eff6ff] px-2.5 py-1 text-xs font-semibold text-[#1d4ed8]">
            <Lock className="size-3 text-[#2563eb]" />
            <span>Your personal data</span>
          </div>
        )}

        {isStreaming ? (
          <div className="whitespace-pre-wrap text-[15px] leading-[1.7] text-[#0b1b3b]">
            {message.content}
            <span className="msg-caret ml-0.5 inline-block align-text-bottom" />
          </div>
        ) : message.content.trim() ? (
          <div className={cn("text-[15px] leading-[1.7]", retryable && "text-[#475d85]")}>
            <MarkdownContent content={message.content} citations={citations} />
          </div>
        ) : (
          <p className="text-[15px] leading-[1.7] text-[#64748b]">No response generated.</p>
        )}

        {!isStreaming && (keyAction || (retryable && onRegenerate)) ? (
          <div className="mt-3 flex flex-wrap items-center gap-3">
            {keyAction ? (
              <a
                href={keyAction === "sign_in" ? "/login" : "/settings/api-keys"}
                className="inline-flex h-8 items-center justify-center gap-1.5 rounded-xl bg-[#2563eb] px-4 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-[#1d4ed8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563eb]/40"
              >
                <KeyRound className="size-3.5" />
                {keyAction === "sign_in" ? "Sign in to Add API Key" : "Add / Update API Key"}
              </a>
            ) : null}
            {retryable && onRegenerate ? (
              <p className="text-xs text-[#566a8f]">
                Something went wrong retrieving that answer.{" "}
                <button
                  type="button"
                  onClick={onRegenerate}
                  className="font-semibold text-[#2563eb] underline-offset-2 transition-colors hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563eb]/35"
                >
                  Try regenerating
                </button>
              </p>
            ) : null}
          </div>
        ) : null}

        {message.calendar_action &&
          (message.calendar_action.type === "timetable_sync" ? (
            <TimetableSyncCard
              eventCount={message.calendar_action.event_count}
              active={activeTimetableSync}
            />
          ) : message.calendar_action.type === "timetable_sync_confirmation" ? (
            <TimetableSyncConfirmationCard
              eventCount={message.calendar_action.event_count}
              onConfirm={onCalendarSyncConfirm}
            />
          ) : message.calendar_action.type === "confirmation_required" ? (
            <CalendarConfirmationCard
              action={message.calendar_action}
              onConfirm={onCalendarSyncConfirm}
            />
          ) : message.calendar_action.type === "calendar_plan" ? (
            <CalendarPlanCard
              action={message.calendar_action}
              onDecision={onCalendarPlanDecision}
            />
          ) : message.calendar_action.type === "connect_required" ? (
            calendarSync && <ConnectCalendarCard action={message.calendar_action} calendarSync={calendarSync} />
          ) : (
            <BookingConfirmationCard
              action={message.calendar_action}
              onDecision={onCalendarPlanDecision}
              onPromptAction={onBookingPrompt}
            />
          ))}

        {citations && citations.length > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {citations.map((c, i) => {
              const isUrl = c.file.startsWith("http://") || c.file.startsWith("https://")
              const hasSource = Boolean(c.path)
              const badge = getAuthBadge(c.authorization, c.visibility)
              const pillClasses = cn(
                "inline-flex items-center gap-1.5 rounded-full border border-[#dce6f7] bg-[#f8fbff] px-2.5 py-1 text-xs font-medium text-[#243656] transition-all duration-150",
                (isUrl || hasSource) &&
                  "cursor-pointer hover:-translate-y-px hover:border-[#93c5fd] hover:bg-[#eff6ff] hover:text-[#1d4ed8]",
              )
              const label = (
                <>
                  <span className="size-1.5 rounded-full bg-[#2563eb]" />
                  <FileText className="size-3 text-[#566a8f]" />
                  {c.title ?? c.file}
                </>
              )
              const viewerTarget = hasSource
                ? {
                    path: c.path!,
                    title: c.title ?? c.file,
                    startLine: c.startLine,
                    endLine: c.endLine,
                  }
                : null

              return (
                <div key={`${c.file}-${i}`} className="inline-flex items-center gap-1.5">
                  {viewerTarget ? (
                    <button
                      type="button"
                      onMouseEnter={() => {
                        if (typeof window !== "undefined" && window.innerWidth < 768) return
                        prefetchDocument(viewerTarget)
                      }}
                      onClick={() => openDocument(viewerTarget)}
                      className={pillClasses}
                      aria-label={`View source: ${c.title ?? c.file}`}
                    >
                      {label}
                    </button>
                  ) : isUrl ? (
                    <a href={c.file} target="_blank" rel="noopener noreferrer" className={pillClasses}>
                      {label}
                    </a>
                  ) : (
                    <span className={pillClasses}>{label}</span>
                  )}
                  {badge}
                </div>
              )
            })}
          </div>
        ) : null}

        {!isStreaming ? (
          <div
            className={cn(
              "msg-actions mt-1.5 flex items-center gap-0.5",
              showActions
                ? "opacity-100"
                : "opacity-100 md:translate-y-0.5 md:opacity-0 md:group-hover:translate-y-0 md:group-hover:opacity-100 md:focus-within:translate-y-0 md:focus-within:opacity-100",
            )}
          >
            <div className="flex items-center gap-0.5">
              <ActionButton label={copied ? "Copied" : "Copy"} onClick={handleCopy} pressed={copied}>
                {copied ? (
                  <Check className="size-3.5 text-[#2563eb]" />
                ) : (
                  <Copy className="size-3.5" />
                )}
              </ActionButton>
              {onRegenerate ? (
                <ActionButton label="Regenerate" onClick={onRegenerate}>
                  <RotateCcw className="size-3.5" />
                </ActionButton>
              ) : null}
            </div>

            <span className="mx-1.5 h-3 w-px bg-[#dce6f7]" aria-hidden="true" />

            <div className="flex items-center gap-0.5">
              <ActionButton
                label="Good response"
                onClick={() => handleFeedback("up")}
                pressed={feedback === "up"}
              >
                <ThumbsUp className="size-3.5" />
              </ActionButton>
              <ActionButton
                label="Bad response"
                onClick={() => handleFeedback("down")}
                pressed={feedback === "down"}
              >
                <ThumbsDown className="size-3.5" />
              </ActionButton>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  )
}

interface ActionButtonProps {
  label: string
  onClick: () => void
  pressed?: boolean
  children: React.ReactNode
}

function ActionButton({ label, onClick, pressed, children }: ActionButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex size-8 items-center justify-center rounded-lg text-[#64748b] transition-all duration-150",
        "hover:bg-[#eff5ff] hover:text-[#0b1b3b]",
        "active:scale-90",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2563eb]/35",
        pressed && "bg-[#eff6ff] text-[#2563eb]",
      )}
    >
      <span className={cn("inline-flex transition-transform duration-200", pressed && "scale-110")}>
        {children}
      </span>
    </button>
  )
}

function ConnectCalendarCard({ action, calendarSync }: {
  action: CalendarActionData
  calendarSync: ReturnType<typeof useGoogleCalendarSync>
}) {
  const { status, error, connect, lastSync } = calendarSync
  if (status === "unavailable") return <p>Google Calendar sync is not available yet.</p>
  const connected = status === "connected" || status === "syncing"
  const isTimetableSyncFlow =
    !action.reason ||
    action.reason === "sync_timetable" ||
    action.reason === "connect_google_calendar"

  let body: string
  if (status === "syncing") {
    body = "Connected — syncing your timetable to Google Calendar now…"
  } else if (connected && lastSync) {
    const created = lastSync.created ?? 0
    const updated = lastSync.updated ?? 0
    const removed = lastSync.removed ?? 0
    body = `Done — your timetable is synced to Google Calendar (${created} created, ${updated} updated, ${removed} removed).`
  } else if (connected) {
    body = isTimetableSyncFlow
      ? "Connected — syncing your timetable automatically. If classes are missing, ask me to sync again."
      : "Connected — your Google Calendar is linked. You can continue your calendar request now."
  } else {
    body =
      action.message ??
      "Connect your Google Calendar to sync your timetable. After you connect, I'll sync your classes automatically."
  }

  return (
    <div className="mt-3 rounded-2xl border border-blue-200 bg-[#f6f9ff] p-4 shadow-2xs animate-in fade-in slide-in-from-bottom-1 duration-300">
      <div className="flex items-start gap-2.5">
        <CalendarCheck className="mt-0.5 size-4 shrink-0 text-[#2563eb]" />
        <div className="min-w-0 flex-1">
          <p className="mb-1 text-xs font-semibold text-[#1d4ed8]">
            {connected ? "Google Calendar connected" : "Connect Google Calendar"}
          </p>
          <p className="text-sm text-[#243656]">{body}</p>
          {error && <p className="mt-1.5 text-xs text-red-600">{error}</p>}
          {connected ? (
            <p className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-emerald-700">
              <Check className="size-3.5" />
              {status === "syncing"
                ? "Auto-sync in progress"
                : lastSync
                  ? "Timetable synced"
                  : "Connected"}
            </p>
          ) : (
            <button
              type="button"
              onClick={() => void connect({ returnTo: "/", reason: action.reason })}
              disabled={status === "loading"}
              className="mt-3 inline-flex items-center gap-2 rounded-xl bg-[#2563eb] px-4 py-2 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[#1d4ed8] disabled:opacity-60"
            >
              <CalendarCheck className="size-4" />
              Connect Google Calendar
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
