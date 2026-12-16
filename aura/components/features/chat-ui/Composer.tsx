"use client"

import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react"
import TextareaAutosize from "react-textarea-autosize"
import { ArrowUp, Mic, Square, Loader2 } from "lucide-react"
import { cn } from "@/lib/utils"
import { useSession } from "next-auth/react"

const MAX_CHARS = 2000

interface ComposerProps {
  inputText: string
  setInputText: (v: string) => void
  loading: boolean
  isRecording: boolean
  isTranscribing: boolean
  recordingVolume?: number
  onSend: (text: string) => void
  onMicClick: () => void
  onStop?: () => void
  remainingQuota?: number | null
  quotaHasOwnKey?: boolean
  campusPulseEnabled?: boolean
  unavailable?: boolean
  variant?: "docked" | "centered"
}

function detectMicSupport(): boolean {
  return (
    typeof navigator !== "undefined" &&
    typeof navigator.mediaDevices?.getUserMedia === "function" &&
    typeof window !== "undefined" &&
    "MediaRecorder" in window
  )
}

export function Composer({
  inputText,
  setInputText,
  loading,
  isRecording,
  isTranscribing,
  recordingVolume = 0,
  onSend,
  onMicClick,
  onStop,
  remainingQuota = null,
  quotaHasOwnKey = false,
  campusPulseEnabled = false,
  unavailable = false,
  variant = "docked",
}: ComposerProps) {
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const [showMic, setShowMic] = useState(false)
  const { data: session, status } = useSession()

  useEffect(() => {
    setShowMic(detectMicSupport())
    if (variant === "docked" && loading && window.matchMedia?.("(pointer: fine)").matches) {
      inputRef.current?.focus({ preventScroll: true })
    }
  }, [variant, loading])

  const isGuest = status === "unauthenticated" || session?.user?.role === "guest"
  const quotaExhausted = remainingQuota === 0
  const pulseStudent = session?.user?.role === "student" && campusPulseEnabled
  const showInput = !quotaExhausted || isGuest || pulseStudent
  const canSend = inputText.trim().length > 0 && !loading && !isRecording && !isTranscribing && !unavailable && showInput
  const nearLimit = inputText.length >= MAX_CHARS * 0.9
  const atLimit = inputText.length >= MAX_CHARS
  const role = (session?.user?.role as string) || ""
  let dynamicPlaceholder = "Ask AURA about DAU…"

  if (role === "student") {
    dynamicPlaceholder = "Ask about your timetable or courses…"
  } else if (role.startsWith("faculty") || role.startsWith("dean") || role === "registrar") {
    dynamicPlaceholder = "Ask AURA anything about DAU…"
  } else if (role === "admin" || role === "superadmin" || role === "admin_staff") {
    dynamicPlaceholder = "Ask about university policies…"
  }

  const submit = () => {
    if (!canSend) return
    inputRef.current?.focus()
    onSend(inputText)
  }

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    submit()
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && e.keyCode !== 229) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div
      className={cn(
        "relative shrink-0",
        variant === "docked"
          ? "max-h-[52dvh] overflow-y-auto bg-background pt-2.5 pb-[env(safe-area-inset-bottom)]"
          : "pt-1",
      )}
    >
      <form
        onSubmit={handleSubmit}
        className="mx-auto w-full max-w-3xl px-4 pb-2 md:px-6 md:pb-3"
      >
        {campusPulseEnabled && role === "student" && showInput && !inputText && !loading && !isRecording && (
          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {[
              ["Review a course", "Post a course review for "],
              ["Review a course by professor", "Post a course review for Professor "],
              ["Review a professor", "Post a professor review for "],
              ["Review campus food", "Post a food review for "],
              ["Report a hostel issue", "Report a hostel issue in Wing "],
            ].map(([label, prompt]) => (
              <button
                type="button"
                key={label}
                className="rounded-full border border-border bg-aura-surface-subtle px-3 py-1 text-xs font-medium text-aura-slate transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
                onClick={() => {
                  setInputText(prompt)
                  inputRef.current?.focus()
                }}
              >
                {label}
              </button>
            ))}
            {!quotaExhausted && (
              <details className="group open:w-full">
                <summary className="w-fit cursor-pointer rounded-full border border-border bg-aura-surface-subtle px-3 py-1 text-xs font-medium text-aura-slate transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover">
                  Top rated
                </summary>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {[
                    ["By cuisine", "Top 5 dishes by cuisine "],
                    ["By canteen", "Top 5 dishes at "],
                    ["Courses", "Top 5 courses by rating"],
                    ["Professors", "Top 5 professors by rating"],
                  ].map(([label, prompt]) => (
                    <button
                      type="button"
                      key={label}
                      className="rounded-full border border-border bg-card px-3 py-1 text-xs font-medium text-aura-slate transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
                      onClick={() => {
                        setInputText(prompt)
                        inputRef.current?.focus()
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </details>
            )}
          </div>
        )}

        {quotaExhausted ? (
          <div className="mb-2 flex flex-col items-center justify-center rounded-2xl border border-border bg-aura-surface-subtle px-5 py-6 text-center shadow-xs">
            <p className="mb-3 text-sm text-aura-slate">
              {isGuest
                ? "You've used today's free questions. Cached public answers are still available."
                : pulseStudent
                  ? "You’ve used today’s questions. You can still post and confirm Campus Pulse feedback."
                  : "You've reached today's question limit."}
            </p>
            {isGuest ? (
              <a
                href="/login"
                className="inline-flex h-9 items-center justify-center gap-1.5 rounded-xl bg-primary px-5 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover"
              >
                Sign in and add your own API key to ask more
              </a>
            ) : quotaHasOwnKey ? (
              <p className="text-xs text-quiet">Your limit resets at 5:30 AM IST. Please try again then.</p>
            ) : (
              <a
                href="/settings/api-keys"
                className="inline-flex h-9 items-center justify-center gap-1.5 rounded-xl bg-primary px-5 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover"
              >
                Add your own API key to ask more
              </a>
            )}
          </div>
        ) : null}

        {showInput ? (
          <div className={cn("composer-thinking-wrap", loading && "is-thinking")}>
            <div
              className={cn(
                "composer-shell group relative z-[1] rounded-[var(--radius-composer)] border bg-card px-3 pb-3 pt-2.5 transition-[border-color,box-shadow]",
                "border-aura-border-strong shadow-composer",
                !loading && "focus-within:border-aura-cobalt",
                isRecording &&
                  !loading &&
                  "border-red-400 focus-within:border-red-500 focus-within:shadow-[0_0_0_3px_rgba(220,38,38,0.14)]",
              )}
            >
              <TextareaAutosize
                ref={inputRef}
                name="question"
                autoComplete="off"
                value={inputText}
                onChange={(e) => setInputText(e.target.value.slice(0, MAX_CHARS))}
                onKeyDown={handleKeyDown}
                minRows={variant === "centered" ? 2 : 1}
                maxRows={7}
                maxLength={MAX_CHARS}
                enterKeyHint="send"
                placeholder={dynamicPlaceholder}
                aria-label="Message AURA"
                className="chat-v2-scroll block min-h-[2.6rem] w-full resize-none overflow-y-auto bg-transparent px-1.5 pb-1.5 pt-1.5 text-base leading-relaxed text-foreground caret-aura-cobalt outline-none placeholder:text-aura-slate"
              />

              <div className="flex items-center justify-between gap-2 pl-1.5">
                <div className="flex min-w-0 items-center gap-1.5 text-xs text-aura-slate">
                  {atLimit || nearLimit ? (
                    <span className={cn("tabular-nums font-medium", atLimit ? "text-destructive" : "text-aura-slate")}>
                      {inputText.length.toLocaleString()}/{MAX_CHARS.toLocaleString()}
                    </span>
                  ) : remainingQuota !== null ? (
                    <span className={cn("font-medium", remainingQuota === 0 ? "text-destructive" : "text-quiet")}>
                      {remainingQuota} {remainingQuota === 1 ? "message" : "messages"} left
                    </span>
                  ) : (
                    <span className="hidden items-center gap-1 sm:inline-flex">
                      <kbd className="rounded border border-border bg-muted px-1.5 py-px font-sans text-[10px] font-medium text-aura-slate">
                        Shift + ↵
                      </kbd>
                      <span>for a new line</span>
                    </span>
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {showMic ? (
                    <div className="relative flex items-center justify-center">
                      {isRecording && (
                        <>
                          <div
                            className="absolute -inset-1 animate-ping rounded-full bg-red-500/25"
                            style={{
                              transform: `scale(${1 + recordingVolume * 1.4})`,
                              opacity: 0.4 + recordingVolume * 0.5,
                            }}
                          />
                          <div
                            className="absolute -inset-2 rounded-full bg-red-500/10 transition-transform duration-75"
                            style={{
                              transform: `scale(${1 + recordingVolume * 0.8})`,
                            }}
                          />
                        </>
                      )}
                      <button
                        type="button"
                        onClick={onMicClick}
                        disabled={isTranscribing || loading || (unavailable && !isRecording)}
                        aria-label={isRecording ? "Stop recording" : "Start voice input"}
                        style={{
                          transform: isRecording
                            ? `scale(${1 + recordingVolume * 0.2})`
                            : undefined,
                        }}
                        className={cn(
                          "relative z-10 inline-flex size-10 items-center justify-center rounded-full transition-colors duration-150 disabled:opacity-50",
                          "active:scale-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40",
                          isRecording
                            ? "bg-red-600 text-white"
                            : "text-aura-slate hover:bg-aura-surface-muted hover:text-aura-cobalt-hover",
                        )}
                      >
                        {isTranscribing ? (
                          <Loader2 className="size-4 animate-spin" />
                        ) : isRecording ? (
                          <Square className="size-3.5 fill-current" />
                        ) : (
                          <Mic className="size-4 text-accent-foreground" />
                        )}
                      </button>
                    </div>
                  ) : null}

                  {loading ? (
                    <button
                      type="button"
                      onClick={onStop}
                      aria-label="Stop generating"
                      className="inline-flex size-10 items-center justify-center rounded-full bg-avatar text-white transition-colors duration-200 hover:bg-avatar/85 active:scale-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40"
                    >
                      <span className="size-2.5 rounded-[3px] bg-current" />
                    </button>
                  ) : (
                    <button
                      type="submit"
                      disabled={!canSend}
                      aria-label="Send message"
                      className={cn(
                        "inline-flex size-10 items-center justify-center rounded-full transition-colors duration-200",
                        "active:scale-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-aura-cobalt/40",
                        canSend
                          ? "bg-primary text-primary-foreground shadow-sm hover:bg-action-hover"
                          : "cursor-not-allowed bg-secondary text-secondary-foreground dark:bg-primary/15 dark:text-primary/75",
                      )}
                    >
                      <ArrowUp className="size-4 stroke-[2.5]" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {!quotaExhausted ? (
          <p className="mt-3 text-balance text-center text-xs text-aura-slate">
            AURA can make mistakes. Check important details with DAU.
          </p>
        ) : null}
      </form>
    </div>
  )
}
