"use client"

import { useCallback, useEffect, useState } from "react"
import { Check, RefreshCw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { toastError, toastSuccess } from "@/lib/toast"

interface ErrorGroup {
  fingerprint: string
  source: "server" | "site" | "browser"
  kind: string
  message: string
  location: string
  stack: string
  occurrences: number
  first_seen: string
  last_seen: string
  last_request_id: string | null
}

const SOURCES = { server: "Backend", site: "Website", browser: "Browser" } as const

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })

/** Errors AURA noticed by itself, grouped, newest first. */
export function ErrorReportsPanel() {
  const [errors, setErrors] = useState<ErrorGroup[] | null>(null)
  const [collecting, setCollecting] = useState(true)
  const [failed, setFailed] = useState(false)

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/errors", { cache: "no-store" })
      if (!res.ok) throw new Error()
      const data = await res.json()
      setErrors(data.errors ?? [])
      setCollecting(data.collecting !== false)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const resolve = async (fingerprint: string) => {
    const before = errors
    setErrors((list) => list?.filter((e) => e.fingerprint !== fingerprint) ?? null)
    try {
      const res = await fetch(`/api/admin/errors/${fingerprint}/resolve`, { method: "POST" })
      if (!res.ok) throw new Error()
      toastSuccess("Marked as fixed. It comes back if it happens again.")
    } catch {
      setErrors(before)
      toastError("Could not mark this error as fixed. Please try again.")
    }
  }

  return (
    <section aria-labelledby="errors-heading" className="mt-6 rounded-2xl border border-border bg-card p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="errors-heading" className="text-base font-semibold tracking-tight text-foreground">Errors</h2>
          <p className="mt-0.5 text-pretty text-sm text-quiet">
            Noticed by AURA itself in the last 30 days. Only where the code failed is kept, never what someone typed.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void load()}
         >
          <RefreshCw className="size-3.5" /> Refresh
        </Button>
      </div>

      {!collecting ? (
        <p className="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Collecting is off on this server.
        </p>
      ) : null}
      {failed ? (
        <p role="alert" className="text-sm text-destructive">Could not load errors.</p>
      ) : errors === null ? (
        <RowsSkeleton label="Loading errors…" rows={3} className="p-0" />
      ) : errors.length === 0 ? (
        <p className="rounded-xl bg-muted px-4 py-6 text-center text-sm text-aura-slate">No open errors.</p>
      ) : (
        <ul className="divide-y divide-border rounded-xl border border-border">
          {errors.map((error) => (
            <li key={error.fingerprint} className="flex items-start gap-3 p-3">
              <details className="min-w-0 flex-1 text-xs">
                <summary className="cursor-pointer">
                  <span className="font-semibold text-aura-navy [overflow-wrap:anywhere]">
                    {error.kind}{error.message ? `: ${error.message}` : ""}
                  </span>
                  <span className="mt-1 block text-aura-slate">
                    {SOURCES[error.source]}, {error.occurrences === 1 ? "once" : `${error.occurrences} times`}, last {when(error.last_seen)}, in {error.location}
                  </span>
                </summary>
                <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-aura-surface-subtle p-3 text-2xs leading-relaxed text-aura-navy-soft">{error.stack || "No code lines were recorded."}</pre>
                <p className="mt-1.5 text-quiet">
                  First seen {when(error.first_seen)}.
                  {error.last_request_id ? <> Search the backend log for <code className="font-mono">{error.last_request_id}</code>.</> : null}
                </p>
              </details>
              <Button variant="outline" size="sm" onClick={() => void resolve(error.fingerprint)}
               >
                <Check className="size-3.5" /> Fixed
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
