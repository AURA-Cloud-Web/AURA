"use client"

import React, { useState, useEffect, useRef } from "react"
import {
  Search,
  Plus,
  Trash2,
  Shield,
  Calendar,
  Loader2,
  CheckCircle2,
  AlertCircle,
  Activity,
  Clock,
  Bug,
  KeyRound,
} from "lucide-react"
import { ComposedChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts"
import { cn } from "@/lib/utils"
import { idempotencyHeader, idempotencyKey, settleIdempotencyKey } from "@/lib/api/idempotency"
import { getErrorMessage, toastError, toastSuccess, toastUndo } from "@/lib/toast"
import { useFieldErrors } from "@/hooks/use-field-errors"
import { FieldError } from "@/components/ui/field-error"
import { DashboardTabs } from "@/components/features/dashboard/DashboardTabs"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { PlatformKeysManager } from "@/components/features/dashboard/PlatformKeysManager"
import { AdminAccessManager } from "@/components/features/dashboard/AdminAccessManager"
import { UserActivityStats } from "@/components/features/dashboard/UserActivityStats"
import { QueryTraceDashboard } from "@/components/features/dashboard/QueryTraceDashboard"
import { RouteLatencyTable } from "@/components/features/dashboard/RouteLatencyTable"
import { BugReportsDashboard } from "@/components/features/dashboard/BugReportsDashboard"

interface Binding {
  id: string
  binding: string
  granted_at: string
  expires_at: string | null
  revoked: boolean
}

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

interface AdminBindingsClientProps {
  /** Shown at /dashboard/admin, beside the person's own student or faculty dashboard. */
  secondary?: boolean
}

export default function AdminBindingsClient({ secondary = false }: AdminBindingsClientProps) {
  const [activeTab, setActiveTab] = useState<"traces" | "access" | "keys" | "bugs" | "latency">("traces")
  const [erpId, setErpId] = useState("")
  const shownErpId = useRef(erpId)
  useEffect(() => {
    shownErpId.current = erpId
  }, [erpId])
  const [searchQuery, setSearchQuery] = useState("")
  const [loading, setLoading] = useState(false)
  const [bindings, setBindings] = useState<Binding[]>([])
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)

  const [newBinding, setNewBinding] = useState("")
  const { show, clearEdited, field, error: fieldError } = useFieldErrors<"binding">()
  const [expiresAt, setExpiresAt] = useState("")
  const [submitting, setSubmitting] = useState(false)
  const [revokingId, setRevokingId] = useState<string | null>(null)

  const [latencyStats, setLatencyStats] = useState<LatencyStats | null>(null)
  const [latencyLoading, setLatencyLoading] = useState(false)
  const [latencyError, setLatencyError] = useState<string | null>(null)
  const [latencyHours, setLatencyHours] = useState(24)

  useEffect(() => {
    if (activeTab !== "latency") return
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
  }, [activeTab, latencyHours])

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!searchQuery.trim()) return

    setLoading(true)
    setError(null)
    setSuccess(null)
    setErpId(searchQuery.trim())

    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(searchQuery.trim())}/bindings`)
      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to fetch bindings")
      }
      setBindings(data.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
      setBindings([])
    } finally {
      setLoading(false)
    }
  }

  const handleAddBinding = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!show({ binding: !newBinding.trim() ? "Enter a role or scope to grant." : undefined }) || !erpId) return

    setSubmitting(true)
    setError(null)
    setSuccess(null)

    try {
      const body = { binding: newBinding.trim(), expires_at: expiresAt || null }
      const key = idempotencyKey(`binding/${erpId}`, body)
      const res = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...idempotencyHeader(key) },
        body: JSON.stringify(body),
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to add binding")
      }

      settleIdempotencyKey(key)
      const successText = `Binding '${newBinding}' successfully added!`
      setSuccess(successText)
      toastSuccess(successText)
      setNewBinding("")
      setExpiresAt("")

      const refreshRes = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`)
      if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
      const refreshData = await refreshRes.json()
      setBindings(refreshData.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
    } finally {
      setSubmitting(false)
    }
  }

  const handleRevokeBinding = async ({ id: bindingId, binding: bindingName, expires_at }: Binding) => {
    setError(null)
    setSuccess(null)
    setRevokingId(bindingId)

    try {
      const res = await fetch(`/api/admin/bindings/${encodeURIComponent(bindingId)}`, {
        method: "DELETE",
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to revoke binding")
      }

      const successText = `Binding '${bindingName}' successfully revoked!`
      setSuccess(successText)
      const bindingsUrl = `/api/admin/users/${encodeURIComponent(erpId)}/bindings`
      const refresh = async () => {
        const refreshRes = await fetch(bindingsUrl)
        if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
        const refreshData = await refreshRes.json()
        // Another person may have been looked up since.
        if (shownErpId.current === erpId) setBindings(refreshData.bindings || [])
      }
      // The old row stays on record as revoked; undo grants the same scope again.
      toastUndo(successText, async () => {
        const restored = await fetch(bindingsUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ binding: bindingName, expires_at }),
        })
        if (!restored.ok) throw new Error("Failed to restore binding")
        setSuccess(null)
        toastSuccess(`Binding '${bindingName}' restored`)
        await refresh()
      })
      await refresh()
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
    } finally {
      setRevokingId(null)
    }
  }

  const tabs = [
    { id: "traces" as const, label: "Query Telemetry", shortLabel: "Queries", icon: Activity },
    { id: "access" as const, label: "Access & Role Bindings", shortLabel: "Access", icon: Shield },
    { id: "keys" as const, label: "Shared API Keys", shortLabel: "Keys", icon: KeyRound },
    { id: "bugs" as const, label: "Bug Reports", shortLabel: "Bugs", icon: Bug },
    { id: "latency" as const, label: "System Latency", shortLabel: "Latency", icon: Clock },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title="Admin Dashboard"
      subtitle="Operational telemetry, role bindings, shared API keys, bug triage, and system latency."
      badge="Admin"
      showCalendarSettings={false}
      activeHref={secondary ? "/dashboard/admin" : undefined}
      showAdminLink={secondary}
      subNav={
        <DashboardTabs
          label="Admin sections"
          tabs={tabs}
          active={activeTab}
          onSelect={setActiveTab}
        />
      }
    >
      {activeTab === "traces" && <QueryTraceDashboard />}

      {activeTab === "bugs" && <BugReportsDashboard />}

      {activeTab === "keys" && <PlatformKeysManager />}

      {activeTab === "access" && (
        <div className="space-y-5">
          <UserActivityStats />
          <AdminAccessManager />

          <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
            <form onSubmit={handleSearch} className="flex flex-col gap-2.5 sm:flex-row">
              <div className="relative flex-1">
                <Search className="absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-quiet" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search user by ERP ID (e.g. 202101001, FAC001)..."
                  className="w-full rounded-xl border border-border bg-aura-surface-subtle py-2.5 pl-10 pr-4 text-sm text-aura-navy-soft outline-none transition-colors placeholder:text-quiet focus:border-aura-cobalt focus:bg-card focus:ring-2 focus:ring-blue-500/15"
                />
              </div>
              <button
                type="submit"
                disabled={loading}
                className="flex items-center justify-center gap-2 rounded-xl bg-primary px-6 py-2.5 text-sm font-semibold text-primary-foreground shadow-xs transition-colors hover:bg-action-hover disabled:opacity-50"
              >
                {loading ? <Loader2 className="size-4 animate-spin" /> : "Lookup"}
              </button>
            </form>

            {error && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-destructive">
                <AlertCircle className="size-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {success && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-600">
                <CheckCircle2 className="size-4 shrink-0" />
                <span>{success}</span>
              </div>
            )}
          </div>

          {erpId && !loading && (
            <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
              <div className="h-fit rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-1">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-aura-navy">
                  <Plus className="size-4 text-aura-cobalt" />
                  Grant Scope
                </h2>
                <form noValidate onChange={clearEdited} onSubmit={handleAddBinding} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-1.5">
                    <label htmlFor={field("binding").id} className="text-[10px] font-bold uppercase tracking-wider text-quiet">
                      Binding String
                    </label>
                    <input
                      {...field("binding")}
                      type="text"
                      value={newBinding}
                      onChange={(e) => setNewBinding(e.target.value)}
                      placeholder="e.g. class_advisor:ICT:2024"
                      required
                      className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-aura-navy-soft outline-none placeholder:text-quiet focus:border-aura-cobalt focus:bg-card"
                    />
                    <FieldError {...fieldError("binding")} />
                    <span className="mt-0.5 text-[10px] leading-normal text-quiet">
                      Roles include faculty_convenor_ug, faculty_convenor_pg, dean_students, dean_faculty, dean_academic, registrar, admin_staff, superadmin, and exam_committee. Scoped bindings include faculty_coord, class_advisor, and course_instructor.
                    </span>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-quiet">
                      Expiration Date
                    </label>
                    <input
                      type="datetime-local"
                      value={expiresAt}
                      onChange={(e) => setExpiresAt(e.target.value)}
                      className="w-full rounded-xl border border-border bg-aura-surface-subtle px-3 py-2 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt focus:bg-card"
                    />
                    <span className="text-[10px] leading-normal text-quiet">
                      Leave empty for permanent bindings.
                    </span>
                  </div>

                  <button
                    type="submit"
                    disabled={submitting}
                    className="mt-1 flex w-full items-center justify-center gap-2 rounded-xl bg-primary py-2 text-xs font-semibold text-primary-foreground transition-colors hover:bg-action-hover disabled:opacity-50"
                  >
                    {submitting ? <Loader2 className="size-3.5 animate-spin" /> : "Grant Binding"}
                  </button>
                </form>
              </div>

              <div className="rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-2">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-aura-navy">
                  <Shield className="size-4 text-aura-cobalt" />
                  Active Bindings (ERP: {erpId})
                </h2>

                {bindings.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-input bg-aura-surface-subtle py-10 text-center">
                    <p className="text-xs text-quiet">No active bindings found for this user.</p>
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    {bindings.map((b) => (
                      <div
                        key={b.id}
                        className={cn(
                          "flex items-center justify-between rounded-xl border px-4 py-3",
                          b.revoked
                            ? "border-red-100 bg-red-50/40 opacity-60"
                            : "border-border bg-aura-surface-subtle",
                        )}
                      >
                        <div className="flex min-w-0 flex-1 flex-col gap-1">
                          <span className="truncate font-mono text-xs font-semibold text-aura-navy">
                            {b.binding}
                          </span>
                          <div className="flex flex-wrap items-center gap-3 text-[11px] text-quiet">
                            <span>Granted: {new Date(b.granted_at).toLocaleDateString()}</span>
                            {b.expires_at && (
                              <span className="flex items-center gap-1 font-medium text-aura-cobalt-hover">
                                <Calendar className="size-3" />
                                Expires: {new Date(b.expires_at).toLocaleDateString()}
                              </span>
                            )}
                            {b.revoked && (
                              <span className="font-semibold text-destructive">Revoked</span>
                            )}
                          </div>
                        </div>
                        {!b.revoked && (
                          <button
                            type="button"
                            onClick={() => handleRevokeBinding(b)}
                            disabled={revokingId === b.id}
                            aria-label={`Revoke ${b.binding}`}
                            className="ml-4 shrink-0 rounded-lg p-2 text-quiet transition-colors hover:bg-red-50 hover:text-destructive disabled:opacity-50"
                          >
                            {revokingId === b.id ? (
                              <Loader2 className="size-4 animate-spin" />
                            ) : (
                              <Trash2 className="size-4" />
                            )}
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {activeTab === "latency" && (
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
      )}
    </WorkspaceShell>
  )
}
