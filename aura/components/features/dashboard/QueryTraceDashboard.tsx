"use client"

import { isAnswerProvider, providerLabels, type AnswerProvider } from "@/lib/answer-provider"
import React, { useState, useEffect, useCallback } from "react"
import {
  Search,
  RefreshCw,
  Clock,
  CheckCircle2,
  XCircle,
  ShieldAlert,
  HelpCircle,
  ChevronLeft,
  ChevronRight,
  Copy,
  Check,
  X,
  FileText,
  Activity,
  Database,
  User,
  Zap,
  Info,
} from "lucide-react"
import { Dialog } from "@/components/ui/dialog"
import { CardsSkeleton, RowsSkeleton } from "@/components/ui/skeleton"
import { formatCount, formatMoment } from "@/lib/format"
import { getErrorMessage, toastError, toastSuccess } from "@/lib/toast"
import { MarkdownContent } from "@/components/ui/markdown-content"

function ProviderTrace({ item, detail = false }: { item: QueryTraceItem; detail?: boolean }) {
  const diagnostics = item.diagnostics
  const attempts = diagnostics?.attempts ?? []
  const names = [...new Set(attempts.map(({ provider }) =>
    isAnswerProvider(provider) ? providerLabels[provider] : "Unknown"
  ))]
  const answer = diagnostics?.answer_provider
  return (
    <div className="mt-1 text-xs text-muted-foreground">
      {diagnostics?.cache_hit ? "Cached" : names.length ? `APIs · ${names.join(" + ")}` : "No API calls recorded"}
      {isAnswerProvider(answer) && item.status === "passed" && (
        <span className="ml-2 font-medium text-foreground">Answer · {providerLabels[answer]}</span>
      )}
      {detail && attempts.length > 0 && (
        <ol className="mt-2 space-y-1 break-words">
          {attempts.map(({ provider, model, tier, outcome }, index) => (
            <li key={index}>
              {index + 1}. {isAnswerProvider(provider) ? providerLabels[provider] : "Unknown"} · {model} · {tier} · {outcome.replaceAll("_", " ")}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

export interface QueryTraceItem {
  id: string
  created_at: string
  erp_id: string | null
  user_role: string | null
  user_dept: string | null
  diagnostics?: {
    cache_hit?: boolean
    answer_provider?: AnswerProvider
    attempts?: Array<{ provider: string; model: string; tier: string; outcome: string }>
  }
  query_text: string
  query_type: string | null
  status: "passed" | "failed" | "flagged" | "fallback" | string
  failure_stage: string
  failure_reason: string | null
  sources_fetched?: Array<{
    file?: string
    title?: string
    score?: number
    start_line?: number
    end_line?: number
    path?: string
    [key: string]: unknown
  }>
  sources_count: number
  answer_preview: string | null
  latency_total_ms: number | null
  latency_guardrail_ms: number | null
  latency_retrieval_ms: number | null
  latency_generation_ms: number | null
  is_personal_data: boolean
}

export interface QueryStats {
  total_queries: number
  passed_count: number
  failed_count: number
  flagged_count: number
  fallback_count: number
  pass_rate: number
  top_failure_cause: string | null
  failure_breakdown: Array<{
    stage: string
    count: number
    percentage: number
  }>
  status_counts: Record<string, number>
  avg_latency_ms: number
  window_hours: number
}

const STAGE_LABELS: Record<string, string> = {
  safety_guardrail: "Safety Guardrail",
  wellness_guardrail: "Wellness Guardrail",
  strict_guardrail: "Strict Guardrail",
  planning: "Planning",
  model_budget: "Model Budget",
  guest_gate: "Guest Gate",
  access_denied: "Access Control",
  academic_scope_missing: "Academic Scope Missing",
  retrieval_empty: "Retrieval Empty",
  context_length_exceeded: "Context Limit Exceeded",
  vllm_timeout: "vLLM Timeout",
  generation_error: "Generation Error",
  none: "None (Passed)",
}

export function QueryTraceDashboard() {
  // Filters & Pagination state
  const [hours, setHours] = useState<number>(24)
  const [statusFilter, setStatusFilter] = useState<string>("all")
  const [stageFilter, setStageFilter] = useState<string>("all")
  const [searchInput, setSearchInput] = useState<string>("")
  const [debouncedSearch, setDebouncedSearch] = useState<string>("")
  const [page, setPage] = useState<number>(1)
  const [pageSize, setPageSize] = useState<number>(20)

  // Data state
  const [stats, setStats] = useState<QueryStats | null>(null)
  const [items, setItems] = useState<QueryTraceItem[]>([])
  const [totalItems, setTotalItems] = useState<number>(0)
  const [totalPages, setTotalPages] = useState<number>(1)
  const [loading, setLoading] = useState<boolean>(false)
  const [statsLoading, setStatsLoading] = useState(true)

  // Drawer state
  const [selectedTrace, setSelectedTrace] = useState<QueryTraceItem | null>(null)
  const [copiedQuery, setCopiedQuery] = useState<boolean>(false)

  // Debounce search input
  useEffect(() => {
    const handler = setTimeout(() => {
      setDebouncedSearch(searchInput.trim())
      setPage(1)
    }, 400)
    return () => clearTimeout(handler)
  }, [searchInput])

  // Fetch KPI Stats
  const fetchStats = useCallback(async () => {
    setStatsLoading(true)
    try {
      const res = await fetch(`/api/admin/queries/stats?hours=${hours}`)
      if (!res.ok) {
        throw new Error("Failed to fetch query statistics")
      }
      const data: QueryStats = await res.json()
      setStats(data)
    } catch (err: unknown) {
      setStats(null)
      toastError(getErrorMessage(err, "Failed to load query stats"))
    } finally {
      setStatsLoading(false)
    }
  }, [hours])

  // Fetch Query Traces List
  const fetchTraces = useCallback(async () => {
    setLoading(true)
    try {
      const params = new URLSearchParams()
      params.set("hours", hours.toString())
      params.set("page", page.toString())
      params.set("page_size", pageSize.toString())
      if (statusFilter && statusFilter !== "all") params.set("status", statusFilter)
      if (stageFilter && stageFilter !== "all") params.set("stage", stageFilter)
      if (debouncedSearch) params.set("search", debouncedSearch)

      const res = await fetch(`/api/admin/queries?${params.toString()}`)
      if (!res.ok) {
        throw new Error("Failed to fetch query traces")
      }
      const data = await res.json()
      setItems(data.items || [])
      setTotalItems(data.total || 0)
      setTotalPages(data.pages || 1)
    } catch (err: unknown) {
      toastError(getErrorMessage(err, "Failed to load query traces"))
    } finally {
      setLoading(false)
    }
  }, [hours, page, pageSize, statusFilter, stageFilter, debouncedSearch])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchStats()
  }, [fetchStats])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchTraces()
  }, [fetchTraces])

  // Copy query text helper
  const handleCopyQuery = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedQuery(true)
      toastSuccess("Query copied to clipboard")
      setTimeout(() => setCopiedQuery(false), 2000)
    } catch {
      toastError("Could not copy query")
    }
  }

  return (
    <div className="space-y-6">
      {/* ── 1. KPI Cards ─────────────────────────────────────────────────── */}
      {statsLoading ? (
        <CardsSkeleton
          label="Loading query statistics…"
          count={4}
          className="grid grid-cols-2 gap-3 space-y-0 sm:gap-4 xl:grid-cols-4"
        />
      ) : !stats?.total_queries ? (
        <p role="status" className="rounded-xl border border-aura-border bg-card p-5 text-sm text-aura-slate">
          {stats
            ? "No queries in this time period."
            : "Query statistics are unavailable. Refresh to try again."}
        </p>
      ) : (
      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        {/* Total Volume */}
        <div className="min-w-0 rounded-2xl border border-border bg-card p-3 shadow-xs sm:p-5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-aura-slate">Total Queries</span>
            <div className="hidden size-8 shrink-0 items-center justify-center rounded-xl sm:flex bg-blue-50 text-aura-cobalt">
              <Activity className="size-4" />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className="text-2xl font-bold text-foreground font-mono">
              {statsLoading ? "—" : formatCount(stats?.total_queries ?? 0)}
            </span>
            <span className="text-xs text-aura-slate">last {hours}h</span>
          </div>
          <div className="mt-2 text-[11px] text-aura-slate flex gap-2">
            <span>Avg latency: <strong className="text-aura-navy-soft">{stats?.avg_latency_ms ?? 0}ms</strong></span>
          </div>
        </div>

        {/* Pass Rate */}
        <div className="min-w-0 rounded-2xl border border-border bg-card p-3 shadow-xs sm:p-5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-aura-slate">Pass Rate</span>
            <div className="hidden size-8 shrink-0 items-center justify-center rounded-xl sm:flex bg-emerald-50 text-emerald-700">
              <CheckCircle2 className="size-4" />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span
              className={`text-2xl font-bold font-mono ${
                (stats?.pass_rate ?? 0) >= 90
                  ? "text-emerald-700"
                  : (stats?.pass_rate ?? 0) >= 75
                  ? "text-amber-700"
                  : "text-destructive"
              }`}
            >
              {stats.pass_rate == null ? "—" : `${stats.pass_rate}%`}
            </span>
            <span className="text-xs text-aura-slate">
              {stats?.passed_count ?? 0} succeeded
            </span>
          </div>
          <div className="mt-2 text-[11px] text-aura-slate">
            <span>Target SLA: &gt; 95%</span>
          </div>
        </div>

        {/* Failed Queries */}
        <div className="min-w-0 rounded-2xl border border-border bg-card p-3 shadow-xs sm:p-5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-aura-slate">Failed Queries</span>
            <div className="hidden size-8 shrink-0 items-center justify-center rounded-xl sm:flex bg-red-50 text-destructive">
              <XCircle className="size-4" />
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span
              className={`text-2xl font-bold font-mono ${
                (stats?.failed_count ?? 0) > 0 ? "text-destructive" : "text-foreground"
              }`}
            >
              {statsLoading ? "—" : formatCount(stats?.failed_count ?? 0)}
            </span>
            <span className="text-xs text-aura-slate">
              +{stats?.flagged_count ?? 0} flagged
            </span>
          </div>
          <div className="mt-2 text-[11px] text-aura-slate">
            <span>{stats?.fallback_count ?? 0} fallback answers</span>
          </div>
        </div>

        {/* Top Failure Cause */}
        <div className="min-w-0 rounded-2xl border border-border bg-card p-3 shadow-xs sm:p-5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-aura-slate">Top Failure Cause</span>
            <div className="hidden size-8 shrink-0 items-center justify-center rounded-xl sm:flex bg-amber-50 text-amber-700">
              <ShieldAlert className="size-4" />
            </div>
          </div>
          <div className="mt-3">
            <span className="text-sm font-semibold text-foreground block break-words sm:text-base" title={stats?.top_failure_cause || "None"}>
              {stats?.top_failure_cause
                ? STAGE_LABELS[stats.top_failure_cause] || stats.top_failure_cause
                : "None"}
            </span>
          </div>
          <div className="mt-2 text-[11px] text-aura-slate">
            {stats?.failure_breakdown && stats.failure_breakdown.length > 0 ? (
              <span>
                {stats.failure_breakdown[0].count} events ({stats.failure_breakdown[0].percentage}%)
              </span>
            ) : (
              <span>Zero failures recorded</span>
            )}
          </div>
        </div>
      </div>

      )}
      {/* ── 2. Filter Bar ─────────────────────────────────────────────────── */}
      <div className="rounded-2xl border border-border bg-card p-4 shadow-sm backdrop-blur-sm">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          {/* Search Bar */}
          <div className="relative min-w-0 flex-1">
            <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 size-4 text-aura-slate" />
            <input
              type="search"
              aria-label="Search queries"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search query text or user ERP ID..."
              className="w-full rounded-xl border border-aura-border-strong bg-aura-surface-muted pl-10 pr-4 py-2 text-xs text-foreground placeholder:text-quiet outline-none transition-colors focus:border-aura-cobalt focus:ring-2 focus:ring-ring/20"
            />
          </div>

          {/* Dropdown Filters */}
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Status Filter */}
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] text-aura-slate">Status:</span>
              <select
                aria-label="Query status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value)
                  setPage(1)
                }}
                className="rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1.5 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt"
              >
                <option value="all">All Statuses</option>
                <option value="passed">Passed</option>
                <option value="failed">Failed</option>
                <option value="flagged">Flagged</option>
                <option value="fallback">Fallback</option>
              </select>
            </div>

            {/* Failure Stage Filter */}
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] text-aura-slate">Stage:</span>
              <select
                aria-label="Processing stage"
                value={stageFilter}
                onChange={(e) => {
                  setStageFilter(e.target.value)
                  setPage(1)
                }}
                className="rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1.5 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt max-w-[160px] truncate"
              >
                <option value="all">All Stages</option>
                {Object.entries(STAGE_LABELS).filter(([stage]) => stage !== "none").map(([stage, label]) => (
                  <option key={stage} value={stage}>{label}</option>
                ))}
              </select>
            </div>

            {/* Time Window */}
            <div className="flex items-center gap-1.5">
              <Clock className="size-3.5 text-aura-slate" />
              <select
                aria-label="Query time range"
                value={hours}
                onChange={(e) => {
                  setHours(Number(e.target.value))
                  setPage(1)
                }}
                className="rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1.5 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt"
              >
                <option value={1}>Last 1 Hour</option>
                <option value={12}>Last 12 Hours</option>
                <option value={24}>Last 24 Hours</option>
                <option value={168}>Last 7 Days</option>
                <option value={720}>Last 30 Days</option>
              </select>
            </div>

            {/* Refresh Button */}
            <button
              onClick={() => {
                fetchStats()
                fetchTraces()
              }}
              disabled={loading || statsLoading}
              title="Refresh telemetry"
              className="flex items-center gap-1.5 rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1.5 text-xs font-medium text-aura-navy-soft hover:bg-muted hover:text-foreground transition-colors disabled:opacity-50"
            >
              <RefreshCw className={`size-3.5 ${loading || statsLoading ? "animate-spin text-aura-cobalt" : ""}`} />
              <span>Refresh</span>
            </button>
          </div>
        </div>
      </div>

      {/* ── 3. Query Trace Table ─────────────────────────────────────────── */}
      <div className="rounded-2xl border border-border bg-card overflow-hidden shadow-sm backdrop-blur-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse max-md:block">
            <thead className="max-md:sr-only">
              <tr className="border-b border-border bg-muted text-aura-slate">
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Time</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">User / Role</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Query</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Status</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Failure Stage</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Sources</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px]">Latency</th>
                <th className="py-3 px-4 font-semibold uppercase tracking-wider text-[10px] text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle-line/60 max-md:block">
              {loading ? (
                <tr>
                  <td colSpan={8}>
                    <RowsSkeleton label="Loading query traces…" rows={8} />
                  </td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-16 text-center text-aura-slate">
                    <Info className="size-5 mx-auto mb-2 text-aura-slate" />
                    <p className="font-medium text-aura-navy-soft">No query traces found</p>
                    <p className="text-[11px] text-aura-slate mt-0.5">Try adjusting the filter criteria or time window.</p>
                  </td>
                </tr>
              ) : (
                items.map((item) => {
                  const statusUpper = (item.status || "").toLowerCase()
                  return (
                    <tr
                      key={item.id}
                      className="hover:bg-aura-surface-muted/30 transition-colors cursor-pointer group max-md:grid max-md:grid-cols-[1fr_auto] max-md:items-center max-md:gap-x-2 max-md:gap-y-2 max-md:p-4 max-md:[&>td]:p-0"
                      onClick={() => setSelectedTrace(item)}
                    >
                      {/* Timestamp */}
                      <td className="py-3 px-4 text-aura-slate whitespace-nowrap font-mono text-[11px] max-md:order-2 max-md:text-right">
                        {formatMoment(item.created_at)}
                      </td>

                      {/* User / Role */}
                      <td className="py-3 px-4 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase tracking-wider ${
                              item.user_role === "student"
                                ? "bg-blue-50 text-aura-cobalt border border-blue-200"
                                : item.user_role === "faculty"
                                ? "bg-indigo-50 text-indigo-700 border border-indigo-200"
                                : item.user_role === "admin"
                                ? "bg-red-50 text-destructive border border-red-200"
                                : "bg-neutral-500/10 text-aura-slate border border-neutral-500/20"
                            }`}
                          >
                            {item.user_role || "Guest"}
                          </span>
                          {item.erp_id && (
                            <span className="text-[11px] font-mono text-aura-navy-soft">
                              {item.erp_id}
                            </span>
                          )}
                        </div>
                      </td>

                      {/* Query Text */}
                      <td className="py-3 px-4 max-w-xs md:max-w-md max-md:order-3 max-md:col-span-2 max-md:max-w-none">
                        <p className="text-aura-navy-soft md:truncate max-md:line-clamp-2 max-md:break-words max-md:text-sm font-medium group-hover:text-foreground" title={item.query_text}>
                          {item.query_text}
                        </p>
                        <ProviderTrace item={item} />
                        {item.is_personal_data && (
                          <span className="inline-block mt-0.5 text-[9px] font-semibold text-indigo-700 bg-indigo-50 px-1.5 py-0.2 rounded border border-indigo-200">
                            Personal Scope
                          </span>
                        )}
                      </td>

                      {/* Status */}
                      <td className="max-md:order-4 py-3 px-4 whitespace-nowrap">
                        {statusUpper === "passed" && (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                            <CheckCircle2 className="size-3" />
                            Passed
                          </span>
                        )}
                        {statusUpper === "failed" && (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-red-50 text-destructive border border-red-200">
                            <XCircle className="size-3" />
                            Failed
                          </span>
                        )}
                        {statusUpper === "flagged" && (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-amber-50 text-amber-700 border border-amber-200">
                            <ShieldAlert className="size-3" />
                            Flagged
                          </span>
                        )}
                        {statusUpper === "fallback" && (
                          <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[10px] font-semibold bg-neutral-500/10 text-aura-slate border border-neutral-500/20">
                            <HelpCircle className="size-3" />
                            Fallback
                          </span>
                        )}
                      </td>

                      {/* Failure Stage */}
                      <td className="max-md:order-5 max-md:text-right py-3 px-4 whitespace-nowrap">
                        {item.failure_stage && item.failure_stage !== "none" ? (
                          <div className="flex flex-col">
                            <span className="text-[11px] font-medium text-destructive">
                              {STAGE_LABELS[item.failure_stage] || item.failure_stage}
                            </span>
                            {item.failure_reason && (
                              <span className="text-[10px] text-aura-slate truncate max-w-[140px]" title={item.failure_reason}>
                                {item.failure_reason}
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="text-[11px] text-aura-slate">—</span>
                        )}
                      </td>

                      {/* Sources */}
                      <td className="max-md:order-6 py-3 px-4 whitespace-nowrap font-mono text-[11px]">
                        {item.sources_count > 0 ? (
                          <span className="inline-flex items-center gap-1 text-aura-navy-soft">
                            <FileText className="size-3 text-aura-cobalt" />
                            {item.sources_count} {item.sources_count === 1 ? "source" : "sources"}
                          </span>
                        ) : (
                          <span className="text-aura-slate">0 sources</span>
                        )}
                      </td>

                      {/* Latency */}
                      <td className="max-md:order-7 max-md:text-right py-3 px-4 whitespace-nowrap font-mono text-[11px]">
                        {item.latency_total_ms != null ? (
                          <span
                            className={
                              item.latency_total_ms > 6000
                                ? "text-destructive"
                                : item.latency_total_ms > 3000
                                ? "text-amber-700"
                                : "text-aura-navy-soft"
                            }
                          >
                            {item.latency_total_ms}ms
                          </span>
                        ) : (
                          <span className="text-aura-slate">—</span>
                        )}
                      </td>

                      {/* Action */}
                      <td className="max-md:order-8 max-md:col-span-2 py-3 px-4 text-right whitespace-nowrap">
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedTrace(item)
                          }}
                          className="max-md:w-full max-md:min-h-9 px-2.5 py-1 rounded-lg bg-aura-surface-muted border border-aura-border-strong text-[11px] font-medium text-aura-navy-soft hover:text-foreground hover:bg-muted transition-colors"
                        >
                          Inspect
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>

        {/* ── Pagination Controls ────────────────────────────────────────── */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-3 border-t border-border px-4 py-3 bg-aura-surface-subtle">
          <div className="text-[11px] text-aura-slate font-sans">
            Showing{" "}
            <span className="font-semibold text-aura-navy-soft">
              {totalItems === 0 ? 0 : (page - 1) * pageSize + 1}
            </span>{" "}
            to{" "}
            <span className="font-semibold text-aura-navy-soft">
              {Math.min(page * pageSize, totalItems)}
            </span>{" "}
            of <span className="font-semibold text-aura-navy-soft">{totalItems}</span> traces
          </div>

          <div className="flex items-center gap-2">
            <select
              aria-label="Queries per page"
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value))
                setPage(1)
              }}
              className="rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2 py-1 text-xs text-aura-navy-soft outline-none"
            >
              <option value={10}>10 / page</option>
              <option value={20}>20 / page</option>
              <option value={50}>50 / page</option>
              <option value={100}>100 / page</option>
            </select>

            <button
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}
              className="flex items-center gap-1 rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1 text-xs text-aura-navy-soft hover:bg-muted disabled:opacity-40 transition-opacity"
            >
              <ChevronLeft className="size-3.5" />
              <span>Prev</span>
            </button>

            <span className="text-xs text-aura-slate px-2 font-mono">
              {page} / {totalPages}
            </span>

            <button
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || loading}
              className="flex items-center gap-1 rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1 text-xs text-aura-navy-soft hover:bg-muted disabled:opacity-40 transition-opacity"
            >
              <span>Next</span>
              <ChevronRight className="size-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* ── 4. Slide-out Inspection Drawer ─────────────────────────────────── */}
      {selectedTrace && (
        <Dialog
          label="Query Trace Details"
          onClose={() => setSelectedTrace(null)}
          className="my-0 ml-auto mr-0 h-dvh max-h-none w-full max-w-none border-l border-border shadow-2xl animate-in slide-in-from-right duration-200 md:max-w-2xl"
        >
          <div className="flex h-full flex-col bg-aura-canvas">
            {/* Header */}
            <div className="flex items-center justify-between p-5 border-b border-border bg-card">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-base font-bold text-foreground font-sans">Query Trace Details</h2>
                  <span className="text-[10px] font-mono text-aura-slate bg-aura-surface-muted px-2 py-0.5 rounded border border-aura-border-strong">
                    {selectedTrace.id.slice(0, 8)}
                  </span>
                </div>
                <p className="text-xs text-aura-slate mt-0.5 font-mono">
                  {formatMoment(selectedTrace.created_at)}
                </p>
              </div>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setSelectedTrace(null)}
                className="p-1.5 rounded-lg text-aura-slate hover:text-foreground hover:bg-aura-surface-muted transition-colors"
              >
                <X className="size-5" />
              </button>
            </div>

            {/* Scrollable Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-6">
              {/* Outcome Banner */}
              <div
                className={`p-4 rounded-xl border flex flex-col gap-2 ${
                  selectedTrace.status === "passed"
                    ? "bg-emerald-50 border-emerald-200 text-emerald-700"
                    : selectedTrace.status === "flagged"
                    ? "bg-amber-50 border-amber-200 text-amber-800"
                    : "bg-red-50 border-red-200 text-destructive"
                }`}
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    {selectedTrace.status === "passed" ? (
                      <CheckCircle2 className="size-4 text-emerald-700" />
                    ) : selectedTrace.status === "flagged" ? (
                      <ShieldAlert className="size-4 text-amber-700" />
                    ) : (
                      <XCircle className="size-4 text-destructive" />
                    )}
                    <span className="text-xs font-bold uppercase tracking-wider">
                      Execution {selectedTrace.status}
                    </span>
                  </div>
                  {selectedTrace.is_personal_data && (
                    <span className="text-[10px] uppercase tracking-wider font-semibold bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded border border-indigo-200">
                      Personal Data
                    </span>
                  )}
                </div>

                {selectedTrace.failure_stage && selectedTrace.failure_stage !== "none" && (
                  <div className="mt-1 text-xs">
                    <p className="font-semibold text-aura-navy-soft">
                      Failure Stage:{" "}
                      <span className="text-aura-cobalt">
                        {STAGE_LABELS[selectedTrace.failure_stage] || selectedTrace.failure_stage}
                      </span>
                    </p>
                    {selectedTrace.failure_reason && (
                      <p className="text-[11px] text-aura-navy-soft mt-1 font-mono bg-muted p-2 rounded border border-subtle-line">
                        {selectedTrace.failure_reason}
                      </p>
                    )}
                  </div>
                )}
              </div>

              {/* Query & User Details */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-aura-slate font-sans">
                    User Query
                  </span>
                  <button
                    onClick={() => handleCopyQuery(selectedTrace.query_text)}
                    className="flex items-center gap-1 text-[11px] text-aura-slate hover:text-foreground transition-colors"
                  >
                    {copiedQuery ? <Check className="size-3 text-emerald-700" /> : <Copy className="size-3" />}
                    <span>{copiedQuery ? "Copied" : "Copy"}</span>
                  </button>
                </div>
                <p className="text-sm font-medium text-foreground bg-muted p-3 rounded-lg border border-aura-border-strong">
                  {selectedTrace.query_text}
                </p>

                <ProviderTrace item={selectedTrace} detail />

                {/* Identity Metadata Pills */}
                <div className="flex flex-wrap gap-2 pt-1 text-[11px]">
                  <div className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-aura-surface-muted border border-aura-border-strong text-aura-navy-soft">
                    <User className="size-3 text-aura-slate" />
                    <span>Role: <strong className="text-foreground capitalize">{selectedTrace.user_role || "guest"}</strong></span>
                  </div>
                  {selectedTrace.erp_id && (
                    <div className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-aura-surface-muted border border-aura-border-strong text-aura-navy-soft font-mono">
                      <span>ERP: <strong className="text-foreground">{selectedTrace.erp_id}</strong></span>
                    </div>
                  )}
                  {selectedTrace.user_dept && (
                    <div className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-aura-surface-muted border border-aura-border-strong text-aura-navy-soft">
                      <span>Dept: <strong className="text-foreground">{selectedTrace.user_dept}</strong></span>
                    </div>
                  )}
                  {selectedTrace.query_type && (
                    <div className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-aura-surface-muted border border-aura-border-strong text-aura-navy-soft font-mono">
                      <span>Type: <strong className="text-foreground">{selectedTrace.query_type}</strong></span>
                    </div>
                  )}
                </div>
              </div>

              {/* Latency Timing Waterfall */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <Zap className="size-4 text-aura-cobalt" />
                    <span className="text-xs font-semibold uppercase tracking-wider text-aura-navy-soft">
                      Timing Waterfall
                    </span>
                  </div>
                  <span className="text-xs font-mono font-bold text-foreground">
                    Total: {selectedTrace.latency_total_ms ?? 0}ms
                  </span>
                </div>

                {/* Waterfall Visual Bar */}
                {selectedTrace.latency_total_ms && selectedTrace.latency_total_ms > 0 ? (
                  <div className="space-y-2">
                    <div className="h-3 w-full rounded-full bg-aura-surface-muted flex overflow-hidden">
                      {selectedTrace.latency_guardrail_ms != null && selectedTrace.latency_guardrail_ms > 0 && (
                        <div
                          style={{
                            width: `${Math.min(
                              100,
                              (selectedTrace.latency_guardrail_ms / selectedTrace.latency_total_ms) * 100
                            )}%`,
                          }}
                          className="bg-indigo-500 h-full"
                          title={`Guardrail: ${selectedTrace.latency_guardrail_ms}ms`}
                        />
                      )}
                      {selectedTrace.latency_retrieval_ms != null && selectedTrace.latency_retrieval_ms > 0 && (
                        <div
                          style={{
                            width: `${Math.min(
                              100,
                              (selectedTrace.latency_retrieval_ms / selectedTrace.latency_total_ms) * 100
                            )}%`,
                          }}
                          className="bg-amber-500 h-full"
                          title={`Retrieval: ${selectedTrace.latency_retrieval_ms}ms`}
                        />
                      )}
                      {selectedTrace.latency_generation_ms != null && selectedTrace.latency_generation_ms > 0 && (
                        <div
                          style={{
                            width: `${Math.min(
                              100,
                              (selectedTrace.latency_generation_ms / selectedTrace.latency_total_ms) * 100
                            )}%`,
                          }}
                          className="bg-emerald-500 h-full"
                          title={`Generation: ${selectedTrace.latency_generation_ms}ms`}
                        />
                      )}
                    </div>

                    {/* Breakdown Numbers */}
                    <div className="grid grid-cols-3 gap-2 pt-1 text-[10px]">
                      <div className="p-2 rounded bg-muted border border-aura-border-strong/40">
                        <div className="flex items-center gap-1 text-accent-foreground font-medium">
                          <span className="size-2 rounded-full bg-indigo-500" />
                          Guardrail
                        </div>
                        <div className="text-xs font-mono font-bold text-aura-navy-soft mt-1">
                          {selectedTrace.latency_guardrail_ms ?? 0}ms
                        </div>
                      </div>

                      <div className="p-2 rounded bg-muted border border-aura-border-strong/40">
                        <div className="flex items-center gap-1 text-amber-700 font-medium">
                          <span className="size-2 rounded-full bg-amber-500" />
                          Retrieval
                        </div>
                        <div className="text-xs font-mono font-bold text-aura-navy-soft mt-1">
                          {selectedTrace.latency_retrieval_ms ?? 0}ms
                        </div>
                      </div>

                      <div className="p-2 rounded bg-muted border border-aura-border-strong/40">
                        <div className="flex items-center gap-1 text-emerald-700 font-medium">
                          <span className="size-2 rounded-full bg-emerald-500" />
                          Generation
                        </div>
                        <div className="text-xs font-mono font-bold text-aura-navy-soft mt-1">
                          {selectedTrace.latency_generation_ms ?? 0}ms
                        </div>
                      </div>
                    </div>
                  </div>
                ) : (
                  <p className="text-[11px] text-aura-slate">Latency timing was not captured for this trace.</p>
                )}
              </div>

              {/* Answer Preview */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-aura-slate font-sans block">
                  Generated Answer / Response
                </span>
                {selectedTrace.answer_preview ? (
                  <div className="rounded-lg bg-muted p-4 border border-aura-border-strong/50 text-xs text-aura-navy-soft leading-relaxed max-h-64 overflow-y-auto">
                    <MarkdownContent content={selectedTrace.answer_preview} />
                  </div>
                ) : (
                  <p className="text-xs text-aura-slate italic">No answer generated.</p>
                )}
              </div>

              {/* Retrieved Sources */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5">
                    <Database className="size-4 text-aura-cobalt" />
                    <span className="text-xs font-semibold uppercase tracking-wider text-aura-navy-soft">
                      Retrieved Knowledge Sources
                    </span>
                  </div>
                  <span className="text-xs font-mono text-aura-slate">
                    {selectedTrace.sources_count} found
                  </span>
                </div>

                {selectedTrace.sources_fetched && selectedTrace.sources_fetched.length > 0 ? (
                  <div className="space-y-2">
                    {selectedTrace.sources_fetched.map((src, i) => (
                      <div
                        key={i}
                        className="p-3 rounded-lg bg-muted border border-aura-border-strong text-xs space-y-1"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-semibold text-aura-navy-soft break-all">
                            {src.title || src.file || src.path || `Source #${i + 1}`}
                          </span>
                          {src.score != null && (
                            <span className="font-mono text-[10px] text-aura-cobalt bg-accent px-1.5 py-0.5 rounded border border-blue-200">
                              Score: {Number(src.score).toFixed(3)}
                            </span>
                          )}
                        </div>
                        {src.file && src.file !== src.title && (
                          <div className="text-[11px] font-mono text-aura-slate truncate">
                            File: {src.file}
                          </div>
                        )}
                        {(src.start_line != null || src.end_line != null) && (
                          <div className="text-[10px] font-mono text-aura-slate">
                            Lines: {src.start_line ?? 1}–{src.end_line ?? "?"}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="p-4 rounded-lg bg-aura-surface-subtle border border-aura-border-strong/30 text-center text-xs text-aura-slate">
                    No knowledge sources retrieved for this turn.
                  </div>
                )}
              </div>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  )
}
