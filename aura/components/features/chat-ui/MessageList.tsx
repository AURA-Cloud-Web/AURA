"use client"

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react"
import { ArrowDown } from "lucide-react"
import { forgetPlace, returnToPlace, savedPlace, savePlace } from "@/lib/scroll-memory"
import { cn } from "@/lib/utils"
import type { CalendarPlanDecision, ChatMessage, Citation } from "@/lib/chat-types"
import type { useGoogleCalendarSync } from "@/hooks/use-google-calendar-sync"
import { Message } from "./Message"
import { StreamingIndicator } from "./StreamingIndicator"

interface MessageListProps {
  /** The chat these messages belong to, to reopen it where the person was reading. */
  threadId?: string | null
  messages: ChatMessage[]
  loading: boolean
  thinkingStep?: string
  activeCitations: Citation[]
  onRegenerate: () => void
  onCalendarCancel?: () => void
  onCalendarSyncConfirm: () => void
  onCalendarPlanDecision?: (decision: CalendarPlanDecision) => void
  onBookingPrompt?: (text: string) => void
  calendarSync?: ReturnType<typeof useGoogleCalendarSync>
  continuation?: boolean
}

export function MessageList({
  threadId,
  messages,
  loading,
  thinkingStep,
  activeCitations,
  onRegenerate,
  onCalendarSyncConfirm,
  onCalendarCancel,
  onCalendarPlanDecision,
  onBookingPrompt,
  calendarSync,
  continuation = false,
}: MessageListProps) {
  const bottomRef = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const stickToBottomRef = useRef(true)
  const [showScrollButton, setShowScrollButton] = useState(false)
  const lastAssistantIndex = messages.findLastIndex((m) => m.role === "assistant")
  const latestTimetableSyncIndex = messages.findLastIndex(
    (m) => m.calendar_action?.type === "timetable_sync",
  )
  const lastMessage = messages[messages.length - 1]
  const assistantHasContentOrAction =
    lastMessage?.role === "assistant" &&
    (Boolean(lastMessage.content) || Boolean(lastMessage.calendar_action))
  const showIndicator = loading && !assistantHasContentOrAction
  const showActiveStepAfterContent =
    loading &&
    assistantHasContentOrAction &&
    Boolean(thinkingStep) &&
    thinkingStep !== "Thinking…"

  const place = threadId ? `chat:${threadId}` : null

  useLayoutEffect(() => {
    const el = containerRef.current?.parentElement
    const top = place ? savedPlace(place) : undefined
    if (!el || top === undefined) return
    stickToBottomRef.current = false
    return returnToPlace(el, top)
  }, [place])

  useEffect(() => {
    const el = containerRef.current?.parentElement
    if (!el) return

    const onScroll = () => {
      const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
      stickToBottomRef.current = distanceFromBottom < 120
      setShowScrollButton(distanceFromBottom >= 120)
      // A chat that was left at its end opens at its end, new messages included.
      if (!place) return
      if (distanceFromBottom < 120) forgetPlace(place)
      else savePlace(place, el.scrollTop)
    }

    el.addEventListener("scroll", onScroll, { passive: true })
    return () => el.removeEventListener("scroll", onScroll)
  }, [place])

  const scrollToBottom = useCallback(() => {
    stickToBottomRef.current = true
    setShowScrollButton(false)
    bottomRef.current?.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth", block: "end" })
  }, [])

  useEffect(() => {
    if (!stickToBottomRef.current) return
    bottomRef.current?.scrollIntoView({
      behavior: "instant",
      block: "end",
    })
  }, [messages, loading, thinkingStep])

  return (
    <div
      ref={containerRef}
      className="relative mx-auto w-full max-w-3xl px-4 md:px-6 py-6 md:py-8"
      role="log"
      aria-label="Conversation"
      aria-live="polite"
      aria-busy={loading}
      aria-atomic="false"
    >
      <div className="space-y-7">
        {continuation ? (
          <div className="flex items-center gap-3 text-xs font-medium text-quiet">
            <span className="h-px flex-1 bg-border" />
            <span className="text-center">Continued from a previous conversation</span>
            <span className="h-px flex-1 bg-border" />
          </div>
        ) : null}
        {messages.map((message, index) => {
          const isStreaming =
            loading &&
            index === lastAssistantIndex &&
            message.role === "assistant" &&
            index === messages.length - 1
          if (isStreaming && !message.content && !message.calendar_action) {
            return null
          }
          const isLatestAssistant =
            message.role === "assistant" && index === messages.length - 1 && !loading
          return (
            <Message
              key={`${message.timestamp ?? index}-${message.role}-${index}`}
              message={message}
              isStreaming={isStreaming}
              showActions={isLatestAssistant}
              citations={message.citations ?? (isStreaming ? activeCitations : undefined)}
              onRegenerate={isLatestAssistant ? onRegenerate : undefined}
              onCalendarCancel={!loading && index === messages.length - 1 ? onCalendarCancel : undefined}
              onCalendarSyncConfirm={
                !loading && index === messages.length - 1 ? onCalendarSyncConfirm : undefined
              }
              onCalendarPlanDecision={
                !loading && index === messages.length - 1 ? onCalendarPlanDecision : undefined
              }
              onBookingPrompt={
                !loading && index === messages.length - 1 ? onBookingPrompt : undefined
              }
              activeTimetableSync={index === latestTimetableSyncIndex}
              calendarSync={message.calendar_action?.type === "connect_required" ? calendarSync : undefined}
            />
          )
        })}
        {!loading && lastMessage?.role === "user" && (
          <div className="flex items-center justify-end gap-3 text-sm text-aura-slate">
            No reply received.
            <button type="button" className="rounded-lg border border-aura-border px-3 py-2 font-medium text-aura-cobalt-hover hover:bg-aura-canvas"
              onClick={onRegenerate}>Try again</button>
          </div>
        )}
        {showIndicator || showActiveStepAfterContent ? (
          <StreamingIndicator thinkingStep={thinkingStep} />
        ) : null}
        <div ref={bottomRef} className="h-2" />
      </div>

      <div className="pointer-events-none sticky bottom-3 z-10 h-0">
        <button
          type="button"
          onClick={scrollToBottom}
          aria-label="Scroll to latest message"
          aria-hidden={!showScrollButton}
          tabIndex={showScrollButton ? 0 : -1}
          className={cn(
            "absolute bottom-0 left-1/2 inline-flex size-9 -translate-x-1/2 items-center justify-center rounded-full border border-border bg-card text-aura-cobalt-hover shadow-[0_6px_20px_-6px_rgba(11,27,59,0.2)] transition-all duration-200",
            "hover:border-hover-line hover:bg-muted active:scale-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/35",
            showScrollButton
              ? "pointer-events-auto scale-100 opacity-100"
              : "pointer-events-none scale-90 opacity-0",
          )}
        >
          <ArrowDown className="size-4" />
        </button>
      </div>
    </div>
  )
}
