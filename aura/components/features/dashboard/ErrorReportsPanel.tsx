"use client"

import { useCallback, useEffect, useState } from "react"
import { Check, RefreshCw, TriangleAlert } from "lucide-react"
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
          <h2 id="errors-heading" className="flex items-center gap-2 text-sm font-semibold text-aura-navy-soft">
            <TriangleAlert className="size-4 text-destructive" /> Errors
          </h2>
          <p className="mt-0.5 text-xs text-aura-slate">
            Noticed by AURA itself in the last 30 days. Only where the code failed is kept, never what someone typed.
          </p>
        </div>
        <button type="button" onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-subtle">
          <RefreshCw className="size-3.5" /> Refresh
        </button>
      </div>

      {!collecting ? (
        <p className="mb-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          Collecting is off on this server.
        </p>
      ) : null}
      {failed ? (
        <p role="alert" className="text-xs text-destructive">Could not load errors.</p>
      ) : errors === null ? (
        <RowsSkeleton label="Loading errors…" rows={3} className="p-0" />
      ) : errors.length === 0 ? (
        <p className="rounded-xl border border-dashed border-input py-8 text-center text-xs text-quiet">No open errors.</p>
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
                    {SOURCES[error.source]} · {error.occurrences === 1 ? "once" : `${error.occurrences} times`} · last {when(error.last_seen)} · {error.location}
                  </span>
                </summary>
                <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-aura-surface-subtle p-3 text-[11px] leading-relaxed text-aura-navy-soft">{error.stack || "No code lines were recorded."}</pre>
                <p className="mt-1.5 text-quiet">
                  First seen {when(error.first_seen)}.
                  {error.last_request_id ? <> Search the backend log for <code className="font-mono">{error.last_request_id}</code>.</> : null}
                </p>
              </details>
              <button type="button" onClick={() => void resolve(error.fingerprint)}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:border-emerald-200 hover:bg-emerald-50 hover:text-emerald-700">
                <Check className="size-3.5" /> Fixed
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
