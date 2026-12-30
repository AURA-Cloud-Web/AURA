"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import Link from "next/link"
import { ArrowRight, Loader2, RotateCcw, SendHorizontal } from "lucide-react"
import { BrandMark } from "@/components/ui/brand-mark"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { useGuidedChat, type Talk } from "@/hooks/use-guided-chat"
import { bookingScript, type Topic } from "@/lib/booking-chat/script"

interface BookingAssistantProps {
  erpId: string
  isFaculty: boolean
  isAdmin?: boolean
  /** Skips the first question. */
  topic?: Topic
}

export function BookingAssistant({ erpId, isFaculty, isAdmin = false, topic }: BookingAssistantProps) {
  const script = useCallback(
    (talk: Talk, again: boolean) => bookingScript(talk, { erpId, isFaculty }, again ? undefined : topic),
    [erpId, isFaculty, topic],
  )
  const { lines, question, busy, pick, send, restart } = useGuidedChat(script)
  const [draft, setDraft] = useState("")
  const end = useRef<HTMLDivElement>(null)
  const options = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLInputElement>(null)
  const answered = lines.some((line) => line.from === "you")

  useEffect(() => {
    // Not scrollIntoView: it also moves the page around the conversation.
    const main = end.current?.closest("main")
    if (main) main.scrollTop = main.scrollHeight
  }, [lines, question, busy])

  // The tapped button is gone after each answer, so the keyboard needs a new place.
  // On a phone the text box would open the keyboard over the options.
  useEffect(() => {
    if (!question || !answered) return
    const typing = question.choices.length === 0 || window.matchMedia("(pointer: fine)").matches
    const next = typing ? box.current : options.current
    next?.focus({ preventScroll: true })
  }, [question, answered])

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!question || !draft.trim()) return
    send(draft)
    setDraft("")
  }

  return (
    <WorkspaceShell
      section="dashboard"
      activeHref="/book"
      title="Booking Assistant"
      subtitle="Tap an option or type your answer. Nothing is saved until you say yes."
      showAdminLink={isAdmin}
      contentClassName="flex min-h-full max-w-3xl flex-col"
      headerActions={
        <button
          type="button"
          onClick={restart}
          disabled={busy !== null || !answered}
          className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-aura-surface-subtle px-3 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:opacity-50"
        >
          <RotateCcw className="size-3.5" /> Main menu
        </button>
      }
    >
      <div className="flex-1">
      <div role="log" aria-label="Conversation" className="space-y-3">
        {lines.map((line, index) => (line.from === "you" ? (
          <div key={line.id} className="flex justify-end">
            <p className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-bubble px-4 py-2.5 text-sm leading-relaxed text-white [overflow-wrap:anywhere]">
              <span className="sr-only">You: </span>{line.text}
            </p>
          </div>
        ) : (
          <div key={line.id} className="flex items-start gap-2.5">
            <span className="mt-1 w-6 shrink-0">
              {lines[index - 1]?.from === "aura" ? null : <BrandMark className="size-6" />}
            </span>
            <div className="max-w-[85%] rounded-2xl rounded-tl-md border border-border bg-card px-4 py-2.5 text-sm leading-relaxed text-aura-navy-soft">
              <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                <span className="sr-only">AURA: </span>{line.text}
              </p>
              {line.link ? (
                <Link href={line.link.href} className="mt-1.5 inline-flex items-center gap-1 text-xs font-semibold text-aura-cobalt hover:underline">
                  {line.link.label} <ArrowRight className="size-3.5" />
                </Link>
              ) : null}
            </div>
          </div>
        )))}
        {busy ? (
          <p className="flex items-center gap-2 pl-9 text-xs text-aura-slate">
            <Loader2 className="size-3.5 animate-spin" /> {busy}
          </p>
        ) : null}
      </div>

      {question && question.choices.length > 0 ? (
        <div ref={options} tabIndex={-1} role="group" aria-label="Options" className="mt-4 flex flex-wrap gap-2 pl-9 outline-none">
          {question.choices.map((choice, index) => (
            <button
              key={index}
              type="button"
              onClick={() => { setDraft(""); pick(choice) }}
              className="flex min-h-10 flex-col items-start justify-center rounded-xl border border-border bg-aura-surface-subtle px-3.5 py-2 text-left text-sm font-medium text-aura-navy transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover"
            >
              {choice.label}
              {choice.detail ? <span className="text-xs font-normal text-quiet">{choice.detail}</span> : null}
            </button>
          ))}
        </div>
      ) : null}

      <div ref={end} className="h-4" />
      </div>

      <form
        onSubmit={submit}
        className="sticky bottom-0 flex gap-2 rounded-2xl border border-border bg-card p-2 focus-within:border-ring focus-within:ring-1 focus-within:ring-ring"
      >
        <input
          ref={box}
          type={question?.input ?? "text"}
          key={question?.input ?? "text"}
          min={question?.min}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder={question?.placeholder ?? ""}
          aria-label="Your answer"
          autoComplete="off"
          maxLength={2100}
          className="min-w-0 flex-1 rounded-xl bg-transparent px-3 py-2 text-sm text-foreground outline-none placeholder:text-quiet"
        />
        <button
          type="submit"
          disabled={!question || !draft.trim()}
          aria-label="Send"
          className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground transition-colors hover:bg-action-hover disabled:opacity-50"
        >
          <SendHorizontal className="size-4" />
        </button>
      </form>
    </WorkspaceShell>
  )
}
