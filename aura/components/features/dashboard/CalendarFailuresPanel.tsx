"use client"

import { useCallback, useEffect, useState } from "react"
import { CalendarX2, RefreshCw } from "lucide-react"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { getErrorMessage, toastError, toastSuccess } from "@/lib/toast"

interface CalendarFailure {
  id: number
  erp_id: string
  course: string | null
  removing: boolean
  attempts: number
  error: string
  failed_at: string
}

const DONE = {
  retry: "Trying again within a minute. It comes back here if it fails again.",
  dismiss: "Taken off the list.",
}

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })

const buttonClass =
  "rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-subtle disabled:opacity-50"

/** Classes AURA gave up on putting in someone's Google Calendar. */
export function CalendarFailuresPanel() {
  const [failures, setFailures] = useState<CalendarFailure[] | null>(null)
  const [total, setTotal] = useState(0)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState<number | null>(null)

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/calendar-failures", { cache: "no-store" })
      if (!res.ok) throw new Error()
      const data = await res.json()
      setFailures(data.failures ?? [])
      setTotal(data.total ?? 0)
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const act = async (id: number, action: "retry" | "dismiss") => {
    setBusy(id)
    try {
      const res = await fetch(`/api/admin/calendar-failures/${id}/${action}`, { method: "POST" })
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.error)
      toastSuccess(DONE[action])
      await load()
    } catch (err) {
      toastError(getErrorMessage(err, "That did not work. Please try again."))
    } finally {
      setBusy(null)
    }
  }

  return (
    <section aria-labelledby="calendar-failures-heading" className="mt-6 rounded-2xl border border-border bg-card p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="calendar-failures-heading" className="flex items-center gap-2 text-sm font-semibold text-aura-navy-soft">
            <CalendarX2 className="size-4 text-destructive" /> Failed calendar syncs
          </h2>
          <p className="mt-0.5 text-xs text-aura-slate">
            Classes that did not reach a Google Calendar after several tries. Try again once the cause is fixed.
          </p>
        </div>
        <button type="button" onClick={() => void load()} className={`inline-flex items-center gap-1.5 ${buttonClass}`}>
          <RefreshCw className="size-3.5" /> Refresh
        </button>
      </div>

      {failed ? (
        <p role="alert" className="text-xs text-destructive">Could not load the failed syncs.</p>
      ) : failures === null ? (
        <RowsSkeleton label="Loading failed syncs…" rows={2} className="p-0" />
      ) : failures.length === 0 ? (
        <p className="rounded-xl border border-dashed border-input py-8 text-center text-xs text-quiet">No failed syncs.</p>
      ) : (
        <>
          <ul className="divide-y divide-border rounded-xl border border-border">
            {failures.map((failure) => {
              const name = `${failure.course ?? "Class"} for ${failure.erp_id}`
              return (
                <li key={failure.id} className="flex flex-wrap items-center justify-between gap-3 p-3 text-xs">
                  <div className="min-w-0 flex-1">
                    <p className="font-semibold text-aura-navy">{failure.removing ? "Removing " : ""}{name}</p>
                    <p className="mt-1 text-aura-slate [overflow-wrap:anywhere]">
                      {when(failure.failed_at)} · tried {failure.attempts === 1 ? "once" : `${failure.attempts} times`}
                      {failure.error ? ` · ${failure.error}` : ""}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-2">
                    <button type="button" disabled={busy !== null} onClick={() => void act(failure.id, "retry")}
                      aria-label={`Try again: ${name}`} className={buttonClass}>Try again</button>
                    <button type="button" disabled={busy !== null} onClick={() => void act(failure.id, "dismiss")}
                      aria-label={`Dismiss: ${name}`} className={buttonClass}>Dismiss</button>
                  </div>
                </li>
              )
            })}
          </ul>
          {total > failures.length ? (
            <p className="mt-2 text-xs text-quiet">Showing the newest {failures.length} of {total}.</p>
          ) : null}
        </>
      )}
    </section>
  )
}
