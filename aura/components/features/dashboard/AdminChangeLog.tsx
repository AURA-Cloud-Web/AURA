"use client"

import { useCallback, useEffect, useState } from "react"
import { History, RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react"
import { LoadMore } from "@/components/ui/load-more"
import { RowsSkeleton } from "@/components/ui/skeleton"
import { toastError } from "@/lib/toast"

interface Change {
  id: number
  at: string
  actor: string
  action: string
  target: string
  detail: string
}

interface Answer {
  changes: Change[]
  check: { intact: boolean; broken_at: number | null; total: number; unchecked: number }
}

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" })

async function read(before?: number): Promise<Answer> {
  const res = await fetch(`/api/admin/changes${before ? `?before=${before}` : ""}`, { cache: "no-store" })
  if (!res.ok) throw new Error()
  return res.json()
}

/** What admins changed, newest first. The server says whether anybody altered the record. */
export function AdminChangeLog() {
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [failed, setFailed] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)

  const load = useCallback(async () => {
    try {
      setAnswer(await read())
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load()
  }, [load])

  const loadMore = async () => {
    setLoadingMore(true)
    try {
      const older = await read(answer?.changes.at(-1)?.id)
      setAnswer((shown) => shown && { ...shown, changes: [...shown.changes, ...older.changes] })
    } catch {
      toastError("Could not load older changes. Please try again.")
    } finally {
      setLoadingMore(false)
    }
  }

  return (
    <section aria-labelledby="changes-heading" className="rounded-2xl border border-border bg-card p-5">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="changes-heading" className="flex items-center gap-2 text-sm font-bold text-aura-navy">
            <History className="size-4 text-aura-cobalt" /> Admin changes
          </h2>
          <p className="mt-0.5 text-xs text-aura-slate">
            Who changed roles, shared API keys and features. Entries can&apos;t be edited or removed.
          </p>
        </div>
        <button type="button" onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-aura-surface-subtle">
          <RefreshCw className="size-3.5" /> Refresh
        </button>
      </div>

      {failed ? (
        <p role="alert" className="text-xs text-destructive">Could not load the changes.</p>
      ) : answer === null ? (
        <RowsSkeleton label="Loading changes…" rows={3} className="p-0" />
      ) : (
        <>
          {!answer.check.intact ? (
            <p role="alert" className="mb-3 flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs font-medium text-destructive">
              <ShieldAlert className="size-4 shrink-0" />
              Entry #{answer.check.broken_at} was altered or removed in the database. Don&apos;t rely on this list from there on.
            </p>
          ) : answer.check.total > 0 ? (
            <p className="mb-3 flex items-start gap-2 text-xs text-aura-slate">
              <ShieldCheck className="size-4 shrink-0 text-chart-2" />
              Checked: nobody has altered {answer.check.total === 1 ? "the entry" : `the ${answer.check.total} entries`}.
              {answer.check.unchecked > 0 ? ` ${answer.check.unchecked} were made with an earlier server secret, so only their order could be checked.` : ""}
            </p>
          ) : null}
          {answer.changes.length === 0 ? (
            <p className="rounded-xl border border-dashed border-input py-8 text-center text-xs text-quiet">Nothing has been changed yet.</p>
          ) : (
            <ul className="divide-y divide-border rounded-xl border border-border">
              {answer.changes.map((change) => (
                <li key={change.id} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-3 py-2.5 text-xs">
                  <span className="min-w-0 text-aura-navy-soft [overflow-wrap:anywhere]">
                    <span className="font-mono font-semibold text-aura-navy">{change.actor}</span> {change.action}{" "}
                    <span className="font-semibold">{change.target}</span>
                    {change.detail ? <span className="text-aura-slate"> ({change.detail})</span> : null}
                  </span>
                  <span className="shrink-0 text-quiet">#{change.id} · {when(change.at)}</span>
                </li>
              ))}
            </ul>
          )}
          {(answer.changes.at(-1)?.id ?? 1) > 1 ? (
            <div className="mt-3"><LoadMore loading={loadingMore} onClick={() => void loadMore()}>Older changes</LoadMore></div>
          ) : null}
        </>
      )}
    </section>
  )
}
