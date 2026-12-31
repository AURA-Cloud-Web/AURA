"use client"

import { useCallback, useEffect, useState } from "react"

import { ErrorNotice, SectionHeading, StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { toastError, toastSuccess } from "@/lib/toast"

interface Entry {
  kind: "review" | "issue"
  id: number
  subject: string
  body: string
  hidden: boolean
  /** An admin has read it since the last report that counted. */
  checked: boolean
  reports: number
  reasons: string[]
}

const REASONS: Record<string, string> = { person: "names or blames someone", rude: "rude or hateful", untrue: "untrue or spam" }

/** Campus Pulse entries that students reported. Three reports hide one until an admin has read it. */
export function PulseReportsPanel() {
  const [entries, setEntries] = useState<Entry[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/pulse", { cache: "no-store" })
      if (!res.ok) throw new Error()
      setEntries((await res.json()).entries)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const decide = async (entry: Entry, action: "hide" | "show") => {
    setBusy(true)
    try {
      const res = await fetch(`/api/admin/pulse/${entry.kind}/${entry.id}/${action}`, { method: "POST" })
      if (!res.ok) throw new Error()
      setEntries((await res.json()).entries)
      toastSuccess(action === "hide" ? "Students can't see it any more" : "Students can see it, and more reports won't hide it")
    } catch {
      toastError("That did not work. Please try again.")
    } finally {
      setBusy(false)
    }
  }

  return (
    <SurfaceCard>
      <SectionHeading title="Reported in Campus Pulse"
        subtitle="Three reports hide an entry until you have read it. Nobody can see who wrote or reported it." className="mb-4" />
      {failed ? (
        <ErrorNotice onRetry={() => void load()}>Could not load the reports.</ErrorNotice>
      ) : entries?.length === 0 ? (
        <p className="rounded-xl bg-muted px-4 py-6 text-center text-sm text-aura-slate">Nothing has been reported.</p>
      ) : (
        <ul className="divide-y divide-border">
          {entries?.map((entry) => (
            <li key={`${entry.kind}:${entry.id}`} className="py-3.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-foreground">{entry.subject}</span>
                <StatusPill tone={entry.hidden ? "warning" : "neutral"}>{entry.hidden ? "Hidden" : "Shown"}</StatusPill>
                {entry.checked ? <span className="text-xs text-quiet">Read by an admin</span> : null}
              </div>
              <p className="mt-1.5 whitespace-pre-wrap text-sm text-aura-navy-soft [overflow-wrap:anywhere]">{entry.body}</p>
              <p className="mt-1.5 text-xs text-aura-slate">
                {entry.reports} {entry.reports === 1 ? "report" : "reports"}
                {entry.reasons.length ? `: ${entry.reasons.map((reason) => REASONS[reason] ?? reason).join(", ")}` : ""}
              </p>
              <div className="mt-2 flex gap-2">
                {!entry.hidden || !entry.checked ? (
                  <Button variant="outline" size="sm" disabled={busy} onClick={() => void decide(entry, "hide")}>
                    {entry.hidden ? "Keep hidden" : "Hide"}
                  </Button>
                ) : null}
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void decide(entry, "show")}>
                  {entry.hidden ? "Show again" : "It is fine"}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </SurfaceCard>
  )
}
