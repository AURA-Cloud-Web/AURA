"use client"

import React, { useState, useEffect } from "react"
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
} from "lucide-react"
import { ComposedChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts"
import { cn } from "@/lib/utils"
import { getErrorMessage, toastError, toastSuccess } from "@/lib/toast"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { AdminAccessManager } from "@/components/features/dashboard/AdminAccessManager"
import { UserActivityStats } from "@/components/features/dashboard/UserActivityStats"
import { QueryTraceDashboard } from "@/components/features/dashboard/QueryTraceDashboard"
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

  const valueRange = q3 - q1
  const scale = valueRange > 0 ? height / valueRange : 0

  const q3Y = y
  const q1Y = y + height
  const medianY = valueRange > 0 ? q3Y + (q3 - median) * scale : y
  const maxY = valueRange > 0 ? q3Y - (max - q3) * scale : y - 10
  const minY = valueRange > 0 ? q1Y + (q1 - min) * scale : y + 10
  const centerX = x + width / 2

  return (
    <g>
      <line x1={centerX} y1={q3Y} x2={centerX} y2={maxY} stroke={fill} strokeWidth={2} />
      <line x1={x + width * 0.25} y1={maxY} x2={x + width * 0.75} y2={maxY} stroke={fill} strokeWidth={2} />

      <line x1={centerX} y1={q1Y} x2={centerX} y2={minY} stroke={fill} strokeWidth={2} />
      <line x1={x + width * 0.25} y1={minY} x2={x + width * 0.75} y2={minY} stroke={fill} strokeWidth={2} />

      <rect x={x} y={q3Y} width={width} height={Math.max(height, 2)} fill={fill} fillOpacity={0.22} stroke={fill} strokeWidth={1.5} rx={4} />

      <line x1={x} y1={medianY} x2={x + width} y2={medianY} stroke="#172554" strokeWidth={2.5} />
    </g>
  )
}

export default function AdminBindingsClient() {
  const [activeTab, setActiveTab] = useState<"traces" | "access" | "bugs" | "latency">("traces")
  const [erpId, setErpId] = useState("")
  const [searchQuery, setSearchQuery] = useState("")
  const [loading, setLoading] = useState(false)
  const [bindings, setBindings] = useState<Binding[]>([])
  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)

  const [newBinding, setNewBinding] = useState("")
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
    if (!newBinding.trim() || !erpId) return

    setSubmitting(true)
    setError(null)
    setSuccess(null)

    try {
      const res = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          binding: newBinding.trim(),
          expires_at: expiresAt || null,
        }),
      })

      const data = await res.json()
      if (!res.ok) {
        throw new Error(data.error || "Failed to add binding")
      }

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

  const handleRevokeBinding = async (bindingId: string, bindingName: string) => {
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
      toastSuccess(successText)

      const refreshRes = await fetch(`/api/admin/users/${encodeURIComponent(erpId)}/bindings`)
      if (!refreshRes.ok) throw new Error("Failed to refresh bindings")
      const refreshData = await refreshRes.json()
      setBindings(refreshData.bindings || [])
    } catch (err) {
      const msg = getErrorMessage(err, "Something went wrong.")
      setError(msg)
      toastError(msg)
    } finally {
      setRevokingId(null)
    }
  }

  const tabs = [
    { id: "traces" as const, label: "Query Telemetry", icon: Activity },
    { id: "access" as const, label: "Access & Role Bindings", icon: Shield },
    { id: "bugs" as const, label: "Bug Reports", icon: Bug },
    { id: "latency" as const, label: "System Latency", icon: Clock },
  ]

  return (
    <WorkspaceShell
      section="dashboard"
      title="Admin Dashboard"
      subtitle="Operational telemetry, role bindings, bug triage, and system latency."
      badge="Admin"
      showCalendarSettings={false}
      subNav={
        <div role="tablist" aria-label="Admin sections" className="flex gap-1.5 overflow-x-auto pb-0.5">
          {tabs.map(({ id, label, icon: Icon }) => {
            const active = activeTab === id
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTab(id)}
                className={cn(
                  "inline-flex shrink-0 items-center gap-2 rounded-xl px-3.5 py-2 text-xs font-semibold transition-all",
                  active
                    ? "bg-[#2563EB] text-white shadow-xs"
                    : "border border-[#E2E8F0] bg-[#F7F9FC] text-[#475569] hover:border-[#93C5FD] hover:bg-white hover:text-[#172554]",
                )}
              >
                <Icon className="size-3.5" />
                {label}
              </button>
            )
          })}
        </div>
      }
    >
      {activeTab === "traces" && <QueryTraceDashboard />}

      {activeTab === "bugs" && <BugReportsDashboard />}

      {activeTab === "access" && (
        <div className="space-y-5">
          <UserActivityStats />
          <AdminAccessManager />

          <div className="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
            <form onSubmit={handleSearch} className="flex flex-col gap-2.5 sm:flex-row">
              <div className="relative flex-1">
                <Search className="absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-[#64748B]" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search user by ERP ID (e.g. 202101001, FAC001)..."
                  className="w-full rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] py-2.5 pl-10 pr-4 text-sm text-[#1E293B] outline-none transition-colors placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white focus:ring-2 focus:ring-blue-500/15"
                />
              </div>
              <button
                type="submit"
                disabled={loading}
                className="flex items-center justify-center gap-2 rounded-xl bg-[#2563EB] px-6 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-[#1D4ED8] disabled:opacity-50"
              >
                {loading ? <Loader2 className="size-4 animate-spin" /> : "Lookup"}
              </button>
            </form>

            {error && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-[#DC2626]">
                <AlertCircle className="size-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            {success && (
              <div className="mt-4 flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-[#059669]">
                <CheckCircle2 className="size-4 shrink-0" />
                <span>{success}</span>
              </div>
            )}
          </div>

          {erpId && !loading && (
            <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
              <div className="h-fit rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-1">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-[#172554]">
                  <Plus className="size-4 text-[#2563EB]" />
                  Grant Scope
                </h2>
                <form onSubmit={handleAddBinding} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-[#64748B]">
                      Binding String
                    </label>
                    <input
                      type="text"
                      value={newBinding}
                      onChange={(e) => setNewBinding(e.target.value)}
                      placeholder="e.g. class_advisor:ICT:2024"
                      required
                      className="w-full rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-2 text-xs text-[#1E293B] outline-none placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white"
                    />
                    <span className="mt-0.5 text-[10px] leading-normal text-[#64748B]">
                      Roles include faculty_convenor_ug, faculty_convenor_pg, dean_students, dean_faculty, dean_academic, registrar, admin_staff, superadmin, and exam_committee. Scoped bindings include faculty_coord, class_advisor, and course_instructor.
                    </span>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <label className="text-[10px] font-bold uppercase tracking-wider text-[#64748B]">
                      Expiration Date
                    </label>
                    <input
                      type="datetime-local"
                      value={expiresAt}
                      onChange={(e) => setExpiresAt(e.target.value)}
                      className="w-full rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-2 text-xs text-[#1E293B] outline-none focus:border-[#2563EB] focus:bg-white"
                    />
                    <span className="text-[10px] leading-normal text-[#64748B]">
                      Leave empty for permanent bindings.
                    </span>
                  </div>

                  <button
                    type="submit"
                    disabled={submitting}
                    className="mt-1 flex w-full items-center justify-center gap-2 rounded-xl bg-[#2563EB] py-2 text-xs font-semibold text-white transition-colors hover:bg-[#1D4ED8] disabled:opacity-50"
                  >
                    {submitting ? <Loader2 className="size-3.5 animate-spin" /> : "Grant Binding"}
                  </button>
                </form>
              </div>

              <div className="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)] md:col-span-2">
                <h2 className="mb-4 flex items-center gap-1.5 text-sm font-bold text-[#172554]">
                  <Shield className="size-4 text-[#2563EB]" />
                  Active Bindings (ERP: {erpId})
                </h2>

                {bindings.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[#CBD5E1] bg-[#F7F9FC] py-10 text-center">
                    <p className="text-xs text-[#64748B]">No active bindings found for this user.</p>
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
                            : "border-[#E2E8F0] bg-[#F7F9FC]",
                        )}
                      >
                        <div className="flex min-w-0 flex-1 flex-col gap-1">
                          <span className="truncate font-mono text-xs font-semibold text-[#172554]">
                            {b.binding}
                          </span>
                          <div className="flex flex-wrap items-center gap-3 text-[11px] text-[#64748B]">
                            <span>Granted: {new Date(b.granted_at).toLocaleDateString()}</span>
                            {b.expires_at && (
                              <span className="flex items-center gap-1 font-medium text-[#1D4ED8]">
                                <Calendar className="size-3" />
                                Expires: {new Date(b.expires_at).toLocaleDateString()}
                              </span>
                            )}
                            {b.revoked && (
                              <span className="font-semibold text-[#DC2626]">Revoked</span>
                            )}
                          </div>
                        </div>
                        {!b.revoked && (
                          <button
                            type="button"
                            onClick={() => handleRevokeBinding(b.id, b.binding)}
                            disabled={revokingId === b.id}
                            aria-label={`Revoke ${b.binding}`}
                            className="ml-4 shrink-0 rounded-lg p-2 text-[#64748B] transition-colors hover:bg-red-50 hover:text-[#DC2626] disabled:opacity-50"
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
        <div className="rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04)]">
          <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
            <h2 className="flex items-center gap-2 text-base font-bold text-[#172554]">
              <Activity className="size-5 text-[#2563EB]" />
              System Latency Metrics
            </h2>
            <div className="flex items-center gap-2">
              <Clock className="size-4 text-[#64748B]" />
              <select
                value={latencyHours}
                onChange={(e) => setLatencyHours(Number(e.target.value))}
                className="rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 py-1.5 text-xs font-medium text-[#1E293B] outline-none focus:border-[#2563EB]"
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
            <div className="mb-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-[#DC2626]">
              <AlertCircle className="size-4 shrink-0" />
              <span>{latencyError}</span>
            </div>
          )}

          {latencyLoading ? (
            <div className="flex items-center justify-center py-20 text-[#2563EB]">
              <Loader2 className="size-6 animate-spin" />
            </div>
          ) : latencyStats && latencyStats.total_requests > 0 ? (
            <div className="space-y-6">
              <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
                {latencyStats.segments.map((seg) => (
                  <div key={seg.name} className="rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] p-4">
                    <div className="mb-1 text-xs font-medium capitalize text-[#64748B]">{seg.name} Latency</div>
                    <div className="flex items-baseline gap-2">
                      <span className="text-xl font-bold text-[#172554]">{seg.median.toFixed(2)}s</span>
                      <span className="text-[10px] font-medium text-[#64748B]">median</span>
                    </div>
                    <div className="mt-2 flex justify-between text-[11px] text-[#64748B]">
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
                      box: [s.q1, s.q3],
                    }))}
                    margin={{ top: 16, right: 20, bottom: 16, left: 16 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                    <XAxis dataKey="name" stroke="#CBD5E1" tick={{ fill: "#475569", fontSize: 12 }} textAnchor="middle" />
                    <YAxis stroke="#CBD5E1" tick={{ fill: "#475569", fontSize: 12 }} unit="s" width={42} />
                    <Tooltip
                      cursor={{ fill: "rgba(37,99,235,0.05)" }}
                      content={({ active, payload }: { active?: boolean; payload?: readonly { payload?: LatencySegment }[] }) => {
                        if (active && payload && payload.length && payload[0].payload) {
                          const data = payload[0].payload
                          return (
                            <div className="space-y-1 rounded-xl border border-[#E2E8F0] bg-white p-3 text-xs shadow-lg">
                              <div className="mb-2 border-b border-[#F1F5F9] pb-1 font-bold capitalize text-[#172554]">
                                {data.name} Phase
                              </div>
                              <div className="flex justify-between gap-4"><span className="text-[#64748B]">Max:</span> <span className="font-mono font-semibold text-[#DC2626]">{data.max.toFixed(3)}s</span></div>
                              <div className="flex justify-between gap-4"><span className="text-[#64748B]">Q3 (75%):</span> <span className="font-mono text-[#172554]">{data.q3.toFixed(3)}s</span></div>
                              <div className="flex justify-between gap-4"><span className="text-[#64748B]">Median:</span> <span className="font-mono font-semibold text-[#2563EB]">{data.median.toFixed(3)}s</span></div>
                              <div className="flex justify-between gap-4"><span className="text-[#64748B]">Q1 (25%):</span> <span className="font-mono text-[#172554]">{data.q1.toFixed(3)}s</span></div>
                              <div className="flex justify-between gap-4"><span className="text-[#64748B]">Min:</span> <span className="font-mono text-[#64748B]">{data.min.toFixed(3)}s</span></div>
                              <div className="mt-2 flex justify-between gap-4 border-t border-[#F1F5F9] pt-1">
                                <span className="text-[#64748B]">Mean:</span> <span className="font-mono font-medium text-[#1E293B]">{data.mean.toFixed(3)}s</span>
                              </div>
                            </div>
                          )
                        }
                        return null
                      }}
                    />
                    <Bar
                      dataKey="box"
                      fill="#2563EB"
                      shape={(props: BoxShapeProps) => <BoxShape {...props} />}
                      barSize={40}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              <div className="text-center text-xs text-[#64748B]">
                Based on {latencyStats.total_requests} requests
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-[#CBD5E1] bg-[#F7F9FC] py-10 text-center">
              <p className="text-xs text-[#64748B]">No latency data available for the selected time range.</p>
            </div>
          )}
        </div>
      )}
    </WorkspaceShell>
  )
}
