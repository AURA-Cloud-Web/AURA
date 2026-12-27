"use client"

import { useEffect, useState } from "react"
import { Activity, AlertCircle, Clock } from "lucide-react"
import { ComposedChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts"
import { getErrorMessage, toastError } from "@/lib/toast"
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
    async function fetchLatency() {
      setLatencyLoading(true)
      setLatencyError(null)
      try {
        const res = await fetch(`/api/admin/latency?hours=${latencyHours}`)
        if (!res.ok) {
          const errData = await res.json()
          throw new Error(errData.error || "Failed to fetch latency stats")
        }
        const data = await res.json()
        setLatencyStats(data)
      } catch (err) {
        const msg = getErrorMessage(err, "Failed to load latency data.")
        setLatencyError(msg)
        toastError(msg)
      } finally {
        setLatencyLoading(false)
      }
    }
    fetchLatency()
  }, [latencyHours])

  return (
    <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-base font-bold text-aura-navy">
          <Activity className="size-5 text-aura-cobalt" />
          System Latency Metrics
        </h2>
        <div className="flex items-center gap-2">
          <Clock className="size-4 text-quiet" />
          <select
            aria-label="Latency time range"
            value={latencyHours}
            onChange={(e) => setLatencyHours(Number(e.target.value))}
            className="rounded-xl border border-border bg-aura-surface-subtle px-3 py-1.5 text-xs font-medium text-aura-navy-soft outline-none focus:border-aura-cobalt"
          >
            <option value={1}>Last 1 Hour</option>
            <option value={12}>Last 12 Hours</option>
            <option value={24}>Last 24 Hours</option>
            <option value={168}>Last 7 Days</option>
            <option value={720}>Last 30 Days</option>
          </select>
        </div>
      </div>

      {latencyError && (
        <div className="mb-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
          <AlertCircle className="size-4 shrink-0" />
          <span>{latencyError}</span>
        </div>
      )}

      {latencyLoading ? (
        <CardsSkeleton
          label="Loading latency…"
          count={4}
          className="grid min-h-[494px] grid-cols-2 content-start gap-3.5 space-y-0 md:grid-cols-4"
          cardClassName="h-28"
        />
      ) : latencyStats && latencyStats.total_requests > 0 ? (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
            {latencyStats.segments.map((seg) => (
              <div key={seg.name} className="rounded-xl border border-border bg-aura-surface-subtle p-4">
                <div className="mb-1 text-xs font-medium capitalize text-quiet">{seg.name} Latency</div>
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-xl font-bold text-aura-navy">{seg.median.toFixed(2)}s</span>
                  <span className="text-[10px] font-medium text-quiet">median</span>
                </div>
                <div className="mt-2 flex flex-wrap justify-between gap-x-2 text-[11px] text-quiet">
                  {seg.p95 !== undefined && <span className="font-semibold text-aura-navy">p95: {seg.p95.toFixed(2)}s</span>}
                  <span>Max: {seg.max.toFixed(2)}s</span>
                  <span>Mean: {seg.mean.toFixed(2)}s</span>
                </div>
              </div>
            ))}
          </div>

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
                            {data.name} Phase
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
          <div className="text-center text-xs text-quiet">
            Based on {latencyStats.total_requests} requests
          </div>
        </div>
      ) : (
        <div className="rounded-xl border border-dashed border-input bg-aura-surface-subtle py-10 text-center">
          <p className="text-xs text-quiet">No latency data available for the selected time range.</p>
        </div>
      )}

      <RouteLatencyTable />
    </div>
  )
}
