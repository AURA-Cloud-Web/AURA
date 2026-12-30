"use client"

import { useEffect, useState } from "react"
import { cn } from "@/lib/utils"

interface RouteLatency {
  method: string
  route: string
  count: number
  p50_ms: number
  p95_ms: number
  max_ms: number
  errors: number
  budget_ms: number
}

function duration(ms: number) {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`
}

/** p50 and p95 of each API route over the last hour, slowest first. */
export function RouteLatencyTable() {
  const [routes, setRoutes] = useState<RouteLatency[] | null>(null)
  const [queue, setQueue] = useState<{ waiting: number; oldest_ms: number; p95_ms: number | null; samples: number } | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    fetch("/api/admin/latency/routes")
      .then(async (res) => {
        if (!res.ok) throw new Error("Route latency unavailable")
        const data = await res.json()
        if (active) {
          setRoutes(data.routes ?? [])
          setQueue(data.chat_queue ?? null)
        }
      })
      .catch(() => active && setFailed(true))
    return () => {
      active = false
    }
  }, [])

  return (
    <section className="mt-8" aria-labelledby="route-latency-heading">
      <h3 id="route-latency-heading" className="text-base font-semibold tracking-tight text-foreground">API routes, last hour</h3>
      <p className="mb-3 mt-1 text-xs text-quiet">
        “Typical” is the middle request. 95 of 100 finish within “Slow”. The list starts empty after each backend restart.
      </p>
      {queue && (
        <p className="mb-3 text-sm text-foreground">
          <strong>Chat queue</strong> · {queue.waiting} waiting on this worker at load time
          {queue.waiting > 0 && ` · Longest wait ${duration(queue.oldest_ms)}`}
          {queue.p95_ms !== null && ` · 95th percentile ${duration(queue.p95_ms)} across ${queue.samples} recent waits`}
        </p>
      )}
      {failed ? (
        <p role="alert" className="text-xs text-destructive">Could not load route latency.</p>
      ) : routes === null ? (
        <div role="status" aria-label="Loading route latency" className="h-40 animate-pulse rounded-xl bg-muted motion-reduce:animate-none" />
      ) : routes.length === 0 ? (
        <p className="rounded-xl border border-dashed border-input py-8 text-center text-xs text-quiet">No requests in the last hour.</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[34rem] text-left text-xs">
            <thead className="bg-aura-surface-subtle text-quiet">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">Route</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Requests</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Typical</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Slow</th>
                <th scope="col" className="px-3 py-2 text-right font-medium">Errors</th>
              </tr>
            </thead>
            <tbody>
              {routes.map((row) => {
                const slow = row.budget_ms > 0 && row.p95_ms > row.budget_ms
                return (
                  <tr key={`${row.method} ${row.route}`} className="border-t border-border text-aura-navy">
                    <td className="px-3 py-2 font-mono">{row.method} {row.route}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.count}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{duration(row.p50_ms)}</td>
                    <td className={cn("px-3 py-2 text-right tabular-nums", slow && "font-bold text-destructive")}>
                      {duration(row.p95_ms)}{slow && <span className="sr-only"> (over budget)</span>}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.errors}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
