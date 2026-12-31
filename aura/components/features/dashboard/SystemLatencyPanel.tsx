"use client"

import { useEffect, useState } from "react"
import { ComposedChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts"
import { getErrorMessage, toastError } from "@/lib/toast"
import { ErrorNotice, SectionHeading, Stats } from "@/components/ui/aura-primitives"
import { inputClass } from "@/components/ui/fields"
import { humanize } from "@/lib/labels"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { RouteLatencyTable } from "@/components/features/dashboard/RouteLatencyTable"

interface LatencySegment {
  name: string
  min: number
  q1: number
  median: number
  q3: number
  /** Missing until the backend that serves it is deployed. */
  p95?: number
  max: number
  mean: number
  count: number
}

interface LatencyStats {
  segments: LatencySegment[]
  total_requests: number
}

interface BoxShapeProps {
  x: number
  y: number
  width: number
  height: number
  fill?: string
  payload?: LatencySegment
}

const BoxShape = (props: BoxShapeProps) => {
  const { x, y, width, height, payload, fill } = props
  if (!payload) return null
  const { min, q1, median, q3, max } = payload

  // Recharts scales each range bar to the full whisker span, including outliers.
  const maxY = y
  const minY = y + height
  const scale = max > min ? height / (max - min) : 0
  const q3Y = maxY + (max - q3) * scale
  const q1Y = maxY + (max - q1) * scale
  const medianY = maxY + (max - median) * scale
  const centerX = x + width / 2

  return (
    <g>
      <line x1={centerX} y1={q3Y} x2={centerX} y2={maxY} stroke={fill} strokeWidth={2} />
      <line x1={x + width * 0.25} y1={maxY} x2={x + width * 0.75} y2={maxY} stroke={fill} strokeWidth={2} />

      <line x1={centerX} y1={q1Y} x2={centerX} y2={minY} stroke={fill} strokeWidth={2} />
      <line x1={x + width * 0.25} y1={minY} x2={x + width * 0.75} y2={minY} stroke={fill} strokeWidth={2} />

      <rect x={x} y={q3Y} width={width} height={Math.max(q1Y - q3Y, 1)} fill={fill} fillOpacity={0.22} stroke={fill} strokeWidth={1.5} rx={4} />

      <line x1={x} y1={medianY} x2={x + width} y2={medianY} stroke="var(--foreground)" strokeWidth={2.5} />
    </g>
  )
}

export function SystemLatencyPanel() {
  const [latencyStats, setLatencyStats] = useState<LatencyStats | null>(null)
  const [latencyLoading, setLatencyLoading] = useState(true)
  const [latencyError, setLatencyError] = useState<string | null>(null)
  const [latencyHours, setLatencyHours] = useState(24)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    setLatencyStats(null)
    async function fetchLatency() {
      setLatencyLoading(true)
      setLatencyError(null)
      try {
        const res = await fetch(`/api/admin/latency?hours=${latencyHours}`, { signal })
        if (!res.ok) {
          const errData = await res.json()
          throw new Error(errData.error || "Failed to fetch latency stats")
        }
        const data = await res.json()
        if (!signal.aborted) setLatencyStats(data)
      } catch (err) {
        if (signal.aborted) return
        const msg = getErrorMessage(err, "Failed to load latency data.")
        setLatencyError(msg)
        toastError(msg)
      } finally {
        if (!signal.aborted) setLatencyLoading(false)
      }
    }
    fetchLatency()
    return () => controller.abort()
  }, [latencyHours])

  return (
    <div className="rounded-2xl border border-border bg-card p-5">
      <SectionHeading
        title="How long an answer takes"
        subtitle={latencyStats?.total_requests ? `Based on ${latencyStats.total_requests} questions` : undefined}
        className="mb-5"
        action={
          <select
            aria-label="Latency time range"
            value={latencyHours}
            onChange={(e) => setLatencyHours(Number(e.target.value))}
            className={inputClass}
          >
            <option value={1}>Last hour</option>
            <option value={12}>Last 12 hours</option>
            <option value={24}>Last 24 hours</option>
            <option value={168}>Last 7 days</option>
            <option value={720}>Last 30 days</option>
          </select>
        }
      />

      {latencyError && <ErrorNotice className="mb-4">{latencyError}</ErrorNotice>}

      {latencyLoading ? (
        <CardsSkeleton
          label="Loading latency…"
          count={4}
          className="grid min-h-[494px] grid-cols-2 content-start gap-3.5 space-y-0 md:grid-cols-4"
          cardClassName="h-28"
        />
      ) : latencyStats && latencyStats.total_requests > 0 ? (
        <div className="space-y-6">
          <Stats
            items={latencyStats.segments.map((seg) => ({
              label: humanize(seg.name),
              value: `${seg.median.toFixed(2)} s`,
              note: `${seg.p95 !== undefined ? `95% within ${seg.p95.toFixed(1)} s, ` : ""}slowest ${seg.max.toFixed(1)} s`,
            }))}
          />

          <div className="h-[360px] w-full pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart
                data={latencyStats.segments.map((s) => ({
                  ...s,
                  box: [s.min, s.max],
                }))}
                margin={{ top: 16, right: 10, bottom: 16, left: 0 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis dataKey="name" angle={-25} height={74} interval={0} stroke="var(--input)" tick={{ fill: "var(--muted-foreground)", fontSize: 12 }} textAnchor="end" />
                <YAxis stroke="var(--input)" tick={{ fill: "var(--muted-foreground)", fontSize: 12 }} unit="s" width={42} />
                <Tooltip
                  cursor={{ fill: "var(--muted)" }}
                  content={({ active, payload }: { active?: boolean; payload?: readonly { payload?: LatencySegment }[] }) => {
                    if (active && payload && payload.length && payload[0].payload) {
                      const data = payload[0].payload
                      return (
                        <div className="space-y-1 rounded-xl border border-border bg-card p-3 text-xs shadow-lg">
                          <div className="mb-2 border-b border-subtle-line pb-1 font-bold capitalize text-aura-navy">
                            {data.name}
                          </div>
                          <div className="flex justify-between gap-4"><span className="text-quiet">Max:</span> <span className="font-mono font-semibold text-destructive">{data.max.toFixed(3)}s</span></div>
                          {data.p95 !== undefined && <div className="flex justify-between gap-4"><span className="text-quiet">p95:</span> <span className="font-mono text-aura-navy">{data.p95.toFixed(3)}s</span></div>}
                          <div className="flex justify-between gap-4"><span className="text-quiet">Q3 (75%):</span> <span className="font-mono text-aura-navy">{data.q3.toFixed(3)}s</span></div>
                          <div className="flex justify-between gap-4"><span className="text-quiet">Median:</span> <span className="font-mono font-semibold text-aura-cobalt">{data.median.toFixed(3)}s</span></div>
                          <div className="flex justify-between gap-4"><span className="text-quiet">Q1 (25%):</span> <span className="font-mono text-aura-navy">{data.q1.toFixed(3)}s</span></div>
                          <div className="flex justify-between gap-4"><span className="text-quiet">Min:</span> <span className="font-mono text-quiet">{data.min.toFixed(3)}s</span></div>
                          <div className="mt-2 flex justify-between gap-4 border-t border-subtle-line pt-1">
                            <span className="text-quiet">Mean:</span> <span className="font-mono font-medium text-aura-navy-soft">{data.mean.toFixed(3)}s</span>
                          </div>
                        </div>
                      )
                    }
                    return null
                  }}
                />
                <Bar
                  dataKey="box"
                  fill="var(--chart-1)"
                  shape={(props: BoxShapeProps) => <BoxShape {...props} />}
                  barSize={40}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </div>
      ) : (
        <p className="rounded-xl bg-muted px-4 py-8 text-center text-sm text-aura-slate">No questions in this time.</p>
      )}

      <RouteLatencyTable />
    </div>
  )
}
