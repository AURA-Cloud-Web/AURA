"use client"

import { isAnswerProvider, providerLabels } from "@/lib/answer-provider"
import { memo, useEffect, useRef, useState } from "react"
import {
  Check,
  Copy,
  RotateCcw,
  ThumbsDown,
  ThumbsUp,
  KeyRound,
  Lock,
  CalendarCheck,
} from "lucide-react"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import type { ChatMessage, Citation, CalendarActionData, CalendarPlanDecision } from "@/lib/chat-types"
import { BrandMark } from "@/components/ui/brand-mark"
import { MarkdownContent } from "@/components/ui/markdown-content"
import { Sources } from "@/components/ui/source-reference"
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
  onCalendarCancel?: () => void
  onCalendarSyncConfirm?: () => void
  onCalendarPlanDecision?: (decision: CalendarPlanDecision) => void
  onBookingPrompt?: (text: string) => void
  calendarSync?: ReturnType<typeof useGoogleCalendarSync>
  activeTimetableSync?: boolean
}

export const Message = memo(function Message({
  message,
  citations: providedCitations,
  onRegenerate,
  isStreaming = false,
  showActions = false,
  onCalendarSyncConfirm,
  onCalendarCancel,
  onCalendarPlanDecision,
  onBookingPrompt,
  calendarSync,
  activeTimetableSync = false,
}: MessageProps) {
  const [copied, setCopied] = useState(false)
  const [feedback, setFeedback] = useState<"up" | "down" | null>(null)
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const citations = isStreaming || message.is_error ? undefined : providedCitations ?? message.citations

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current)
    }
  }, [])

  if (message.role === "user") {
    return (
      <div className="msg-enter flex justify-end">
        <div className="max-w-[88%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-bubble px-4 py-3 text-[15px] leading-relaxed text-white [overflow-wrap:anywhere] sm:max-w-[78%]">
          <span className="sr-only">You </span>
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
    toast.message(feedback === value ? "Rating removed" : "Rating marked for this view only")
  }

  const isTokenLimit = message.limit_type === "token_limit" || message.error_code === "AURA-CTX-001"
  const keyAction = !isTokenLimit ? message.error_action : undefined
  const retryable = !isTokenLimit && !message.calendar_action && message.limit_type !== "auth_rejected" &&
    (message.error_code
      ? ["RAG_PIPELINE_ERROR", "VLLM_TIMEOUT", "REQUEST_DEADLINE", "MODEL_BUDGET_EXCEEDED"].includes(message.error_code)
      : message.is_error)

  return (
    <article className="msg-enter group min-w-0 [overflow-wrap:anywhere]" aria-label="AURA response">
      <div className="mb-3 flex items-center gap-2 text-sm font-semibold">
        <BrandMark className="size-7" isActive={isStreaming} />
        AURA
        {!message.is_error && isAnswerProvider(message.answer_provider) && (
          <span className="rounded-md border border-border px-1.5 py-0.5 text-xs font-medium text-muted-foreground">
            {providerLabels[message.answer_provider]}
          </span>
        )}
        {message.is_error && <span className="text-xs font-medium text-destructive">Response incomplete</span>}
      </div>
      <div className="min-w-0">
        {message.is_personal_data && (
          <div className="mb-2 inline-flex select-none items-center gap-1.5 rounded-lg border border-blue-200 bg-accent px-2.5 py-1 text-xs font-semibold text-aura-cobalt-hover">
            <Lock className="size-3 text-aura-cobalt" />
            <span>Your personal data</span>
          </div>
        )}

        {isStreaming ? (
          <div className="whitespace-pre-wrap text-base leading-[1.7] text-foreground">
            {message.content}
            <span className="msg-caret ml-0.5 inline-block align-text-bottom" />
          </div>
        ) : message.content.trim() ? (
          <div className={cn("text-base leading-[1.7]", retryable && "text-aura-slate")}>
            <MarkdownContent content={message.content} citations={citations} />
          </div>
        ) : message.calendar_action ? null : (
          <p className="text-[15px] leading-[1.7] text-quiet">No response generated.</p>
        )}

        {!isStreaming && (keyAction || (retryable && onRegenerate)) ? (
          <div className="mt-3 flex flex-wrap items-center gap-3">
            {keyAction ? (
              <a
                href={keyAction === "sign_in" ? "/login" : "/settings/api-keys"}
                className="inline-flex h-8 items-center justify-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40"
              >
                <KeyRound className="size-3.5" />
                {keyAction === "sign_in" ? "Sign in to Add API Key" : "Add / Update API Key"}
              </a>
            ) : null}
            {retryable && onRegenerate ? (
              <p className="text-xs text-aura-slate">
                AURA couldn’t finish this reply.{" "}
                <button
                  type="button"
                  onClick={onRegenerate}
                  className="font-semibold text-aura-cobalt underline-offset-2 transition-colors hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/35"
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
              onCancel={onCalendarCancel}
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

        {citations?.length ? (
          <Sources citations={citations} />
        ) : !isStreaming && !message.is_error && !message.calendar_action && !message.is_personal_data ? (
          <p className="mt-3 text-xs text-aura-slate">No sources were provided for this reply.</p>
        ) : null}

        {!isStreaming && message.content.trim() ? (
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
                  <Check className="size-3.5 text-aura-cobalt" />
                ) : (
                  <Copy className="size-3.5" />
                )}
              </ActionButton>
              {onRegenerate && !message.is_error && !message.calendar_action ? (
                <ActionButton label="Regenerate" onClick={onRegenerate}>
                  <RotateCcw className="size-3.5" />
                </ActionButton>
              ) : null}
            </div>

            {!message.is_error && <>
            <span className="mx-1.5 h-3 w-px bg-border" aria-hidden="true" />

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
            </>}
          </div>
        ) : null}
      </div>
    </article>
  )
})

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
      aria-pressed={pressed}
      title={label}
      className={cn(
        "inline-flex size-10 items-center justify-center rounded-lg text-quiet transition-colors duration-150",
        "hover:bg-aura-surface-muted hover:text-foreground",
        "active:scale-90",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/35",
        pressed && "bg-accent text-aura-cobalt",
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
      ? "Google Calendar is connected. Ask AURA to sync your timetable."
      : "Connected — your Google Calendar is linked. You can continue your calendar request now."
  } else {
    body =
      action.message ??
      "Connect your Google Calendar to sync your timetable. After you connect, I'll sync your classes automatically."
  }

  return (
    <div className="mt-3 rounded-2xl border border-blue-200 bg-aura-surface-subtle p-4 shadow-2xs animate-in fade-in slide-in-from-bottom-1 duration-300">
      <div className="flex items-start gap-2.5">
        <CalendarCheck className="mt-0.5 size-4 shrink-0 text-aura-cobalt" />
        <div className="min-w-0 flex-1">
          <p className="mb-1 text-xs font-semibold text-aura-cobalt-hover">
            {connected ? "Google Calendar connected" : "Connect Google Calendar"}
          </p>
          <p className="text-sm text-aura-navy-soft">{body}</p>
          {error && <p className="mt-1.5 text-xs text-destructive">{error}</p>}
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
              className="mt-3 inline-flex items-center gap-2 rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover disabled:opacity-60"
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
