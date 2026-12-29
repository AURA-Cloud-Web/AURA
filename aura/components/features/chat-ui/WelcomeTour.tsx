"use client"

import { useEffect, useState } from "react"
import { CalendarDays, FileSearch, Gauge, MessageSquare, X } from "lucide-react"
import { Dialog } from "@/components/ui/dialog"

const seenKey = (scope: string) => `aura-tour-v1:${encodeURIComponent(scope)}`

function stepsFor(faculty: boolean) {
  return [
    {
      icon: MessageSquare, title: "Ask in your own words",
      text: faculty
        ? "Try “What is the faculty leave policy?” or “Which classes do I teach on Friday?” Follow-up questions work too."
        : "Try “What are my classes tomorrow?” or “What is the attendance policy?” Follow-up questions work too.",
    },
    {
      icon: FileSearch, title: "Check the source",
      text: "Answers about rules, fees and dates link to the university document they come from. AURA can be wrong, so open the source before you rely on one.",
    },
    {
      icon: CalendarDays, title: "Your dashboard",
      text: faculty
        ? "The Dashboard holds your teaching schedule, appointment requests and office hours. Connect Google Calendar in Settings to add your classes to it."
        : "The Dashboard holds your timetable, study goals and appointments with faculty. Connect Google Calendar in Settings to add your classes to it.",
    },
    {
      icon: Gauge, title: "Questions per day",
      text: "Everyone shares a daily limit. If you run out, add your own free Gemini or Groq key in Settings, under API Keys.",
    },
  ]
}

/** Offered on the start page until someone takes it or turns it down. Never opens by itself. */
export function WelcomeTour({ scope, faculty }: { scope: string; faculty: boolean }) {
  const [offered, setOffered] = useState(false)
  const [step, setStep] = useState<number | null>(null)

  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setOffered(localStorage.getItem(seenKey(scope)) === null)
    } catch {
      // Without storage it would be offered on every visit.
    }
  }, [scope])

  const finish = () => {
    setStep(null)
    setOffered(false)
    try { localStorage.setItem(seenKey(scope), "1") } catch { /* offered again next time */ }
  }

  if (!offered) return null
  const steps = stepsFor(faculty)
  const current = step === null ? null : steps[step]

  return (
    <>
      <div className="mx-4 mt-3 flex flex-wrap items-center justify-center gap-x-2 text-sm text-aura-slate sm:mx-7">
        <span>New to AURA?</span>
        <button type="button" onClick={() => setStep(0)} className="min-h-10 font-semibold text-aura-cobalt-hover hover:underline">
          Take a quick tour
        </button>
        <button type="button" onClick={finish} aria-label="No thanks, hide the tour" title="Hide"
          className="inline-flex size-8 items-center justify-center rounded-lg text-quiet hover:bg-muted hover:text-aura-navy">
          <X className="size-3.5" />
        </button>
      </div>
      {current && step !== null ? (
        <Dialog label="Quick tour" onClose={finish} className="m-auto w-[min(92vw,26rem)] rounded-2xl p-6 shadow-xl">
          <div aria-live="polite">
            <current.icon className="size-7 text-aura-cobalt" />
            <h2 className="mt-3 text-lg font-bold text-aura-navy">{current.title}</h2>
            <p className="mt-1.5 min-h-24 text-sm leading-relaxed text-aura-slate">{current.text}</p>
          </div>
          <div className="mt-4 flex items-center justify-between gap-3">
            <span className="text-xs text-aura-slate">{step + 1} of {steps.length}</span>
            <div className="flex gap-2">
              {step > 0 ? (
                <button type="button" onClick={() => setStep(step - 1)}
                  className="min-h-10 rounded-xl border border-border px-4 text-sm font-semibold text-aura-navy-soft hover:bg-aura-surface-subtle">Back</button>
              ) : null}
              <button type="button" autoFocus onClick={() => (step + 1 < steps.length ? setStep(step + 1) : finish())}
                className="min-h-10 rounded-xl bg-primary px-5 text-sm font-semibold text-primary-foreground hover:bg-action-hover">
                {step + 1 < steps.length ? "Next" : "Start asking"}
              </button>
            </div>
          </div>
        </Dialog>
      ) : null}
    </>
  )
}
