"use client"

import { useEffect, useState } from "react"
import { CalendarDays, CheckCircle2, Download, FileSearch, Gauge, MessageSquare, Share, Smartphone, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { usePWAInstall } from "@/hooks/use-pwa-install"

const seenKey = (scope: string) => `aura-tour-v1:${encodeURIComponent(scope)}`

function stepsFor(faculty: boolean) {
  return [
    {
      kind: "info" as const,
      icon: MessageSquare, title: "Ask in your own words",
      text: faculty
        ? "Try “What is the faculty leave policy?” or “Which classes do I teach on Friday?” Follow-up questions work too."
        : "Try “What are my classes tomorrow?” or “What is the attendance policy?” Follow-up questions work too.",
    },
    {
      kind: "info" as const,
      icon: FileSearch, title: "Check the source",
      text: "Answers about rules, fees and dates link to the university document they come from. AURA can be wrong, so open the source before you rely on one.",
    },
    {
      kind: "info" as const,
      icon: CalendarDays, title: "Your dashboard",
      text: faculty
        ? "The Dashboard holds your teaching schedule, appointment requests and office hours. Connect Google Calendar in Settings to add your classes to it."
        : "The Dashboard holds your timetable, study goals and appointments with faculty. Connect Google Calendar in Settings to add your classes to it.",
    },
    {
      kind: "info" as const,
      icon: Gauge, title: "Questions per day",
      text: "Everyone shares a daily limit. If you run out, add your own free Gemini or Groq key in Settings, under API Keys.",
    },
    {
      kind: "install" as const,
      icon: Smartphone, title: "Get AURA as an app",
      text: "Install AURA on your home screen or desktop for one-tap access, class reminders, and saved offline drafts.",
    },
  ]
}

/** Offered on the start page until someone takes it or turns it down. Never opens by itself. */
export function WelcomeTour({ scope, faculty }: { scope: string; faculty: boolean }) {
  const [offered, setOffered] = useState(false)
  const [step, setStep] = useState<number | null>(null)
  const { canInstall, isInstalled, installing, isIos, isAndroid, promptInstall } = usePWAInstall()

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
        <Button variant="ghost" size="icon" onClick={finish} aria-label="No thanks, hide the tour" title="Hide"
         >
          <X className="size-3.5" />
        </Button>
      </div>
      {current && step !== null ? (
        <Dialog label="Quick tour" onClose={finish} className="m-auto w-[min(92vw,26rem)] rounded-2xl p-6 shadow-xl">
          <div aria-live="polite">
            <current.icon className="size-7 text-aura-cobalt" />
            <h2 className="mt-3 text-lg font-bold text-aura-navy">{current.title}</h2>
            <p className="mt-1.5 min-h-16 text-sm leading-relaxed text-aura-slate">{current.text}</p>
            {current.kind === "install" ? (
              <div className="mt-3 min-h-10">
                {isInstalled ? (
                  <p className="inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-medium text-aura-cobalt-hover">
                    <CheckCircle2 className="size-3.5" aria-hidden="true" />
                    Already installed on this device
                  </p>
                ) : canInstall ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={installing}
                    onClick={() => {
                      void promptInstall()
                    }}
                  >
                    <Download aria-hidden="true" />
                    {installing ? "Installing…" : "Install app"}
                  </Button>
                ) : (
                  <p className="rounded-xl border border-border bg-muted/50 px-3 py-2 text-xs leading-relaxed text-aura-navy-soft">
                    {isIos ? (
                      <>
                        In Safari, tap <Share className="inline size-3.5 align-text-bottom text-aura-cobalt" aria-hidden="true" />{" "}
                        <span className="font-semibold text-foreground">Share</span>, then{" "}
                        <span className="font-semibold text-foreground">Add to Home Screen</span>.
                      </>
                    ) : isAndroid ? (
                      <>
                        Open your browser menu (<span className="font-semibold text-foreground">⋮</span>) and tap{" "}
                        <span className="font-semibold text-foreground">Install app</span>.
                      </>
                    ) : (
                      <>
                        Click the <span className="font-semibold text-foreground">Install</span> icon in your browser address bar or menu.
                      </>
                    )}
                  </p>
                )}
              </div>
            ) : null}
          </div>
          <div className="mt-4 flex items-center justify-between gap-3">
            <span className="text-xs text-aura-slate">{step + 1} of {steps.length}</span>
            <div className="flex gap-2">
              {step > 0 ? (
                <Button variant="outline" onClick={() => setStep(step - 1)}
                 >Back</Button>
              ) : null}
              <Button autoFocus onClick={() => (step + 1 < steps.length ? setStep(step + 1) : finish())}
               >
                {step + 1 < steps.length ? "Next" : "Start asking"}
              </Button>
            </div>
          </div>
        </Dialog>
      ) : null}
    </>
  )
}
