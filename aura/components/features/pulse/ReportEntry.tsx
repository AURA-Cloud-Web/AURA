"use client"

import { useState } from "react"
import { Flag, Loader2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { pulse } from "@/lib/pulse"
import { getErrorMessage, toastError } from "@/lib/toast"

const REASONS = [
  { value: "person", label: "It names or blames someone" },
  { value: "rude", label: "It is rude or hateful" },
  { value: "untrue", label: "It is untrue or spam" },
]

/** Lets a student tell admins about one review or hostel problem. */
export function ReportEntry({ kind, id }: { kind: "review" | "issue"; id: number }) {
  const [step, setStep] = useState<"closed" | "asking" | "sending" | "sent">("closed")

  const send = async (reason: string) => {
    setStep("sending")
    try {
      await pulse("/reports", { method: "POST", body: { kind, id, reason } })
      setStep("sent")
    } catch (err) {
      setStep("asking")
      toastError(getErrorMessage(err, "Your report wasn't sent. Please try again."))
    }
  }

  if (step === "sent") return <p role="status" className="mt-2 text-xs text-aura-slate">Thanks. An admin will look at it.</p>
  if (step === "closed") {
    return (
      <Button variant="ghost" size="sm" onClick={() => setStep("asking")} className="-ml-2 mt-1 text-quiet">
        <Flag aria-hidden="true" /> Report
      </Button>
    )
  }
  return (
    <div role="group" aria-label="What is wrong with it?" className="mt-2 rounded-xl bg-muted p-3">
      <p className="flex items-center gap-2 text-xs font-semibold text-foreground">
        What is wrong with it? {step === "sending" ? <Loader2 className="size-3.5 animate-spin" /> : null}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        {REASONS.map((reason) => (
          <Button key={reason.value} variant="outline" size="sm" disabled={step === "sending"} onClick={() => void send(reason.value)}>
            {reason.label}
          </Button>
        ))}
        <Button variant="ghost" size="sm" disabled={step === "sending"} onClick={() => setStep("closed")}>Cancel</Button>
      </div>
    </div>
  )
}
