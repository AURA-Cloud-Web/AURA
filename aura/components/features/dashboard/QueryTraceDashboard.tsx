"use client"

import { isAnswerProvider, providerLabels, type AnswerProvider } from "@/lib/answer-provider"
import React, { useState, useEffect, useCallback } from "react"
import { Search, RefreshCw, ChevronLeft, ChevronRight, Copy, Check, X, Info } from "lucide-react"
import { Stats, StatusPill, type StatusTone } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { inputClass } from "@/components/ui/fields"
import { humanize } from "@/lib/labels"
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
      {diagnostics?.cache_hit ? "Cached" : names.length ? `Tried ${names.join(" + ")}` : "No model was called"}
      {isAnswerProvider(answer) && item.status === "passed" && (
        <span className="ml-2 font-medium text-foreground">Answered by {providerLabels[answer]}</span>
      )}
      {detail && diagnostics?.searches?.map((row, index) => (
        <div key={index} className="mt-2 space-y-1">
          <p className="font-medium text-foreground">
            Search {index + 1}{row.failed ? " failed" : ""}
            {row.roster ? " · Public listing" : ""}
            {row.rewritten ? " · Reworded" : ""}
            {row.recovered ? " · Recovered from original question" : ""}
          </p>
          <p>Keyword {row.lexical} · Vector {row.dense} · Original {row.original} · Combined {row.fused} · Ranked {row.ranked} · Selected {row.selected}</p>
          <p>Filter counts · Missing words {row.word_misses} · Low score {row.low_scores} · Unscored {row.unscored}</p>
        </div>
      ))}
      {detail && attempts.length > 0 && (
        <ol className="mt-2 space-y-1 break-words">
          {attempts.map(({ provider, model, tier, outcome }, index) => (
            <li key={index}>
              {index + 1}. {isAnswerProvider(provider) ? providerLabels[provider] : "Unknown"} {model}, {tier}: {outcome.replaceAll("_", " ")}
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
    searches?: Array<Record<string, number>>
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
  answer_budget?: { target_percent: number; eligible: number; misses: number; allowed: number; remaining: number | null }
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
  safety_guardrail: "Safety check",
  wellness_guardrail: "Wellness check",
  strict_guardrail: "Strict check",
  planning: "Planning",
  model_budget: "Model budget",
  guest_gate: "Guest limit",
  access_denied: "No access",
  academic_scope_missing: "Year or branch missing",
  retrieval_empty: "Nothing found",
  context_length_exceeded: "Too long for the model",
  vllm_timeout: "Model timed out",
  generation_error: "Writing the answer failed",
  none: "None",
}

const TIMINGS = [
  { key: "latency_guardrail_ms", label: "Safety check", color: "bg-chart-3" },
  { key: "latency_retrieval_ms", label: "Search", color: "bg-chart-1" },
  { key: "latency_generation_ms", label: "Writing", color: "bg-chart-2" },
] as const

const STATUS_TONES: Record<string, StatusTone> = { passed: "success", failed: "error", flagged: "warning" }

const seconds = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`)

// Only save the fixed dropdown choices. Search text may contain a question or a student ID.
const FILTER_KEY = "aura:query-traces:filters:v1"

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

  const saveFilters = () => {
    try {
      sessionStorage.setItem(FILTER_KEY, JSON.stringify({ hours, statusFilter, stageFilter }))
      toastSuccess("Filters saved for this tab. Search text stays private.")
    } catch {
      toastError("This browser blocked saving filters.")
    }
  }

  const restoreFilters = () => {
    try {
      const stored = sessionStorage.getItem(FILTER_KEY)
      if (!stored) return toastError("Save filters in this tab first.")
      const view = JSON.parse(stored)
      if (![1, 12, 24, 168, 720].includes(view.hours) ||
          !["all", "passed", "failed", "flagged", "fallback"].includes(view.statusFilter) ||
          !["all", ...Object.keys(STAGE_LABELS)].includes(view.stageFilter)) {
        return toastError("Save your filters again to update this view.")
      }
      setHours(view.hours)
      setStatusFilter(view.statusFilter)
      setStageFilter(view.stageFilter)
      setSearchInput("")
      setDebouncedSearch("")
      setPage(1)
    } catch {
      toastError("Could not restore saved filters.")
    }
  }

  // Debounce search input
  useEffect(() => {
    const handler = setTimeout(() => {
      setDebouncedSearch(searchInput.trim())
      setPage(1)
    }, 400)
    return () => clearTimeout(handler)
  }, [searchInput])

  // Fetch KPI Stats
  const statsRequest = React.useRef<AbortController | null>(null)
  const fetchStats = useCallback(async () => {
    statsRequest.current?.abort()
    const controller = new AbortController()
    statsRequest.current = controller
    const { signal } = controller
    setStatsLoading(true)
    try {
      const res = await fetch(`/api/admin/queries/stats?hours=${hours}`, { signal })
      if (!res.ok) {
        throw new Error("Failed to fetch query statistics")
      }
      const data: QueryStats = await res.json()
      if (!signal.aborted) setStats(data)
    } catch (err: unknown) {
      if (signal.aborted) return
      setStats(null)
      toastError(getErrorMessage(err, "Failed to load query stats"))
    } finally {
      if (!signal.aborted) setStatsLoading(false)
    }
  }, [hours])

  // Fetch Query Traces List
  const tracesRequest = React.useRef<AbortController | null>(null)
  const fetchTraces = useCallback(async () => {
    tracesRequest.current?.abort()
    const controller = new AbortController()
    tracesRequest.current = controller
    const { signal } = controller
    setLoading(true)
    try {
      const params = new URLSearchParams()
      params.set("hours", hours.toString())
      params.set("page", page.toString())
      params.set("page_size", pageSize.toString())
      if (statusFilter && statusFilter !== "all") params.set("status", statusFilter)
      if (stageFilter && stageFilter !== "all") params.set("stage", stageFilter)
      if (debouncedSearch) params.set("search", debouncedSearch)

      const res = await fetch(`/api/admin/queries?${params.toString()}`, { signal })
      if (!res.ok) {
        throw new Error("Failed to fetch query traces")
      }
      const data = await res.json()
      if (signal.aborted) return
      setItems(data.items || [])
      setTotalItems(data.total || 0)
      setTotalPages(data.pages || 1)
    } catch (err: unknown) {
      if (signal.aborted) return
      toastError(getErrorMessage(err, "Failed to load query traces"))
    } finally {
      if (!signal.aborted) setLoading(false)
    }
  }, [hours, page, pageSize, statusFilter, stageFilter, debouncedSearch])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchStats()
    return () => statsRequest.current?.abort()
  }, [fetchStats])

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchTraces()
    return () => tracesRequest.current?.abort()
  }, [fetchTraces])

  const budget = stats?.answer_budget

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
        <Stats
          items={[
            {
              label: "Questions",
              value: formatCount(stats.total_queries),
              note: `${seconds(stats.avg_latency_ms ?? 0)} on average`,
            },
            {
              label: "Answered",
              value: stats.pass_rate == null ? "—" : `${stats.pass_rate}%`,
              note: `${formatCount(stats.passed_count ?? 0)} answers across all queries`,
              tone: (stats.pass_rate ?? 0) >= 90 ? "success" : (stats.pass_rate ?? 0) >= 75 ? "warning" : "error",
            },
            {
              label: "Failed",
              value: formatCount(stats.failed_count ?? 0),
              note: `${stats.flagged_count ?? 0} flagged, ${stats.fallback_count ?? 0} fallback answers`,
              tone: stats.failed_count > 0 ? "error" : undefined,
            },
            {
              label: "Most common cause",
              value: (
                <span className="text-base leading-snug tracking-normal">
                  {stats.top_failure_cause ? STAGE_LABELS[stats.top_failure_cause] || humanize(stats.top_failure_cause) : "None"}
                </span>
              ),
              note: stats.failure_breakdown?.[0]
                ? `${stats.failure_breakdown[0].count} times, ${stats.failure_breakdown[0].percentage}% of failures`
                : "Nothing failed",
            },
          ]}
        />
      )}
      {!statsLoading && budget && budget.remaining !== null && (
        <p className="text-sm text-aura-slate">
          <strong className="text-foreground">{budget.target_percent}% answer target</strong>
          {" · "}{formatCount(budget.misses)} failures or fallbacks in {formatCount(budget.eligible)} eligible queries.
          {" "}{budget.remaining < 0
            ? `Over budget by ${formatCount(-budget.remaining)}.`
            : `${formatCount(budget.remaining)} of ${formatCount(budget.allowed)} allowed misses left.`}
          {" "}Excludes flagged queries and clarification requests.
        </p>
      )}
      <div className="flex flex-wrap items-center justify-end gap-2">
        <span className="mr-auto text-xs text-quiet">Saved filters exclude search text and last for this tab.</span>
        <Button size="sm" variant="ghost" onClick={saveFilters}>Save filters</Button>
        <Button size="sm" variant="outline" onClick={restoreFilters}>Restore filters</Button>
      </div>
      <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-quiet" aria-hidden="true" />
          <input
            type="search"
            aria-label="Search queries"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search words or a person's ID"
            className={`${inputClass} pl-9`}
          />
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-[1fr_1fr_1fr_auto]">
          <select
            aria-label="Query status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value)
              setPage(1)
            }}
            className={inputClass}
          >
            <option value="all">Any result</option>
            <option value="passed">Passed</option>
            <option value="failed">Failed</option>
            <option value="flagged">Flagged</option>
            <option value="fallback">Fallback</option>
          </select>
          <select
            aria-label="Processing stage"
            value={stageFilter}
            onChange={(e) => {
              setStageFilter(e.target.value)
              setPage(1)
            }}
            className={inputClass}
          >
            <option value="all">Any cause</option>
            {Object.entries(STAGE_LABELS).filter(([stage]) => stage !== "none").map(([stage, label]) => (
              <option key={stage} value={stage}>{label}</option>
            ))}
          </select>
          <select
            aria-label="Query time range"
            value={hours}
            onChange={(e) => {
              setHours(Number(e.target.value))
              setPage(1)
            }}
            className={inputClass}
          >
            <option value={1}>Last hour</option>
            <option value={12}>Last 12 hours</option>
            <option value={24}>Last 24 hours</option>
            <option value={168}>Last 7 days</option>
            <option value={720}>Last 30 days</option>
          </select>
          <Button
            variant="outline"
            onClick={() => {
              fetchStats()
              fetchTraces()
            }}
            disabled={loading || statsLoading}
          >
            <RefreshCw className={loading || statsLoading ? "animate-spin" : ""} aria-hidden="true" />
            Refresh
          </Button>
        </div>
      </div>

      {/* ── 3. Query Trace Table ─────────────────────────────────────────── */}
      <div className="overflow-hidden rounded-2xl border border-border bg-card">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border-collapse max-md:block">
            <thead className="max-md:sr-only">
              <tr className="border-b border-border bg-muted text-aura-slate">
                <th className="px-4 py-3 font-medium">Time</th>
                <th className="px-4 py-3 font-medium">Person</th>
                <th className="px-4 py-3 font-medium">Question</th>
                <th className="px-4 py-3 font-medium">Result</th>
                <th className="px-4 py-3 font-medium">Cause</th>
                <th className="px-4 py-3 font-medium">Sources</th>
                <th className="px-4 py-3 font-medium">Took</th>
                <th className="px-4 py-3"><span className="sr-only">Details</span></th>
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
                    <p className="font-medium text-aura-navy-soft">No questions found</p>
                    <p className="text-2xs text-aura-slate mt-0.5">Try other filters or a longer time.</p>
                  </td>
                </tr>
              ) : (
                items.map((item) => {
                  return (
                    <tr
                      key={item.id}
                      className="hover:bg-aura-surface-muted/30 transition-colors cursor-pointer group max-md:grid max-md:grid-cols-[1fr_auto] max-md:items-center max-md:gap-x-2 max-md:gap-y-2 max-md:p-4 max-md:[&>td]:p-0"
                      onClick={() => setSelectedTrace(item)}
                    >
                      {/* Timestamp */}
                      <td className="py-3 px-4 text-aura-slate whitespace-nowrap tabular-nums max-md:order-2 max-md:text-right">
                        {formatMoment(item.created_at)}
                      </td>

                      {/* User / Role */}
                      <td className="py-3 px-4 whitespace-nowrap">
                        <span className="font-medium text-foreground">{humanize(item.user_role || "guest")}</span>
                        {item.erp_id && <span className="ml-1.5 text-quiet">{item.erp_id}</span>}
                      </td>

                      {/* Query Text */}
                      <td className="py-3 px-4 max-w-xs md:max-w-md max-md:order-3 max-md:col-span-2 max-md:max-w-none">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedTrace(item)
                          }}
                          title={item.query_text}
                          className="block max-w-full text-left text-aura-navy-soft md:truncate max-md:line-clamp-2 max-md:break-words max-md:text-sm font-medium group-hover:text-foreground"
                        >
                          {item.query_text}
                        </button>
                        <ProviderTrace item={item} />
                        {item.is_personal_data && (
                          <StatusPill tone="blue" className="mt-1">Personal data</StatusPill>
                        )}
                      </td>

                      {/* Status */}
                      <td className="max-md:order-4 py-3 px-4 whitespace-nowrap">
                        <StatusPill tone={STATUS_TONES[item.status?.toLowerCase()] ?? "neutral"}>{humanize(item.status || "unknown")}</StatusPill>
                      </td>

                      {/* Failure Stage */}
                      <td className="max-md:order-5 max-md:text-right py-3 px-4 whitespace-nowrap">
                        {item.failure_stage && item.failure_stage !== "none" ? (
                          <div className="flex flex-col">
                            <span className="font-medium text-destructive">
                              {STAGE_LABELS[item.failure_stage] || humanize(item.failure_stage)}
                            </span>
                            {item.failure_reason && (
                              <span className="text-2xs text-aura-slate truncate max-w-[140px]" title={item.failure_reason}>
                                {humanize(item.failure_reason)}
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="text-2xs text-aura-slate">—</span>
                        )}
                      </td>

                      {/* Sources */}
                      <td className="max-md:order-6 py-3 px-4 whitespace-nowrap tabular-nums">
                        {item.sources_count > 0 ? (
                          <span className="text-aura-navy-soft">
                            {item.sources_count} {item.sources_count === 1 ? "source" : "sources"}
                          </span>
                        ) : (
                          <span className="text-aura-slate">0 sources</span>
                        )}
                      </td>

                      {/* Latency */}
                      <td className="max-md:order-7 max-md:text-right py-3 px-4 whitespace-nowrap tabular-nums">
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
                            {seconds(item.latency_total_ms)}
                          </span>
                        ) : (
                          <span className="text-aura-slate">—</span>
                        )}
                      </td>

                      {/* Action */}
                      <td className="whitespace-nowrap px-4 py-3 text-right max-md:hidden">
                        <Button variant="outline" size="sm"
                          onClick={(e) => {
                            e.stopPropagation()
                            setSelectedTrace(item)
                          }}

                        >
                          Details
                        </Button>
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
          <div className="text-xs text-aura-slate">
            {" "}
            <span className="font-semibold text-aura-navy-soft">
              {totalItems === 0 ? 0 : (page - 1) * pageSize + 1}
            </span>{" "}
            to{" "}
            <span className="font-semibold text-aura-navy-soft">
              {Math.min(page * pageSize, totalItems)}
            </span>{" "}
            of <span className="font-semibold text-aura-navy-soft">{totalItems}</span> questions
          </div>

          <div className="flex flex-wrap items-center justify-center gap-2">
            <select
              aria-label="Queries per page"
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value))
                setPage(1)
              }}
              className={`${inputClass} w-auto shrink-0`}
            >
              <option value={10}>10 per page</option>
              <option value={20}>20 per page</option>
              <option value={50}>50 per page</option>
              <option value={100}>100 per page</option>
            </select>

            <Button variant="outline" size="sm"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || loading}

            >
              <ChevronLeft className="size-3.5" />
              <span>Previous</span>
            </Button>

            <span className="whitespace-nowrap px-1 text-xs tabular-nums text-aura-slate">
              {page} of {totalPages}
            </span>

            <Button variant="outline" size="sm"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || loading}

            >
              <span>Next</span>
              <ChevronRight className="size-3.5" />
            </Button>
          </div>
        </div>
      </div>

      {/* ── 4. Slide-out Inspection Drawer ─────────────────────────────────── */}
      {selectedTrace && (
        <Dialog
          label="Question details"
          onClose={() => setSelectedTrace(null)}
          className="my-0 ml-auto mr-0 h-dvh max-h-none w-full max-w-none border-l border-border animate-in slide-in-from-right duration-200 md:max-w-2xl"
        >
          <div className="flex h-full flex-col bg-aura-canvas">
            {/* Header */}
            <div className="flex items-center justify-between p-5 border-b border-border bg-card">
              <div>
                <h2 className="text-base font-semibold text-foreground">Question details</h2>
                <p className="mt-0.5 text-xs text-aura-slate">{formatMoment(selectedTrace.created_at)}, ID {selectedTrace.id.slice(0, 8)}</p>
              </div>
              <Button variant="ghost" size="icon"
                aria-label="Close"
                onClick={() => setSelectedTrace(null)}

              >
                <X className="size-5" />
              </Button>
            </div>

            {/* Scrollable Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-6">
              <section className="space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <p className="text-base font-medium text-foreground [overflow-wrap:anywhere]">{selectedTrace.query_text}</p>
                  <Button variant="ghost" size="sm" onClick={() => handleCopyQuery(selectedTrace.query_text)}>
                    {copiedQuery ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
                    {copiedQuery ? "Copied" : "Copy"}
                  </Button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <StatusPill tone={STATUS_TONES[selectedTrace.status?.toLowerCase()] ?? "neutral"}>
                    {humanize(selectedTrace.status || "unknown")}
                  </StatusPill>
                  {selectedTrace.is_personal_data && <StatusPill tone="blue">Personal data</StatusPill>}
                </div>
                {selectedTrace.failure_stage && selectedTrace.failure_stage !== "none" && (
                  <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm">
                    <p className="font-semibold text-destructive">
                      {STAGE_LABELS[selectedTrace.failure_stage] || humanize(selectedTrace.failure_stage)}
                    </p>
                    {selectedTrace.failure_reason && (
                      <p className="mt-1 text-aura-navy-soft [overflow-wrap:anywhere]">{selectedTrace.failure_reason}</p>
                    )}
                  </div>
                )}
                <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
                  {([
                    ["Role", humanize(selectedTrace.user_role || "guest")],
                    ["ID", selectedTrace.erp_id],
                    ["Department", selectedTrace.user_dept],
                    ["Type", selectedTrace.query_type && humanize(selectedTrace.query_type)],
                  ] as const).filter(([, value]) => value).map(([name, value]) => (
                    <div key={name} className="min-w-0">
                      <dt className="text-xs text-quiet">{name}</dt>
                      <dd className="font-medium text-foreground [overflow-wrap:anywhere]">{value}</dd>
                    </div>
                  ))}
                </dl>
                <ProviderTrace item={selectedTrace} detail />
              </section>

              {/* Latency Timing Waterfall */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <h3 className="flex items-baseline justify-between text-sm font-semibold text-foreground">
                  Time taken
                  <span className="tabular-nums">{seconds(selectedTrace.latency_total_ms ?? 0)}</span>
                </h3>

                {/* Waterfall Visual Bar */}
                {selectedTrace.latency_total_ms && selectedTrace.latency_total_ms > 0 ? (
                  <div className="space-y-3">
                    <div aria-hidden="true" className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-muted">
                      {TIMINGS.map(({ key, color }) => (
                        <div
                          key={key}
                          className={color}
                          style={{ width: `${Math.min(100, ((selectedTrace[key] ?? 0) / (selectedTrace.latency_total_ms ?? 1)) * 100)}%` }}
                        />
                      ))}
                    </div>
                    <dl className="grid grid-cols-3 gap-2 text-sm">
                      {TIMINGS.map(({ key, label, color }) => (
                        <div key={key}>
                          <dt className="flex items-center gap-1.5 text-xs text-aura-slate">
                            <span aria-hidden="true" className={`size-2 rounded-full ${color}`} /> {label}
                          </dt>
                          <dd className="mt-0.5 font-semibold tabular-nums text-foreground">{seconds(selectedTrace[key] ?? 0)}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                ) : (
                  <p className="text-sm text-aura-slate">The time was not recorded.</p>
                )}
              </div>

              {/* Answer Preview */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <h3 className="text-sm font-semibold text-foreground">Answer</h3>
                {selectedTrace.answer_preview ? (
                  <div className="max-h-64 overflow-y-auto text-sm leading-relaxed text-aura-navy-soft">
                    <MarkdownContent content={selectedTrace.answer_preview} />
                  </div>
                ) : (
                  <p className="text-sm text-aura-slate">There was no answer.</p>
                )}
              </div>

              {/* Retrieved Sources */}
              <div className="rounded-xl border border-border bg-card p-4 space-y-3">
                <h3 className="flex items-baseline justify-between text-sm font-semibold text-foreground">
                  Sources <span className="font-normal tabular-nums text-quiet">{selectedTrace.sources_count}</span>
                </h3>
                {selectedTrace.sources_fetched && selectedTrace.sources_fetched.length > 0 ? (
                  <ul className="divide-y divide-border">
                    {selectedTrace.sources_fetched.map((src, i) => (
                      <li key={i} className="flex items-start justify-between gap-3 py-2.5 text-sm">
                        <span className="min-w-0">
                          <span className="block break-words font-medium text-foreground">
                            {src.title || src.file || src.path || `Source ${i + 1}`}
                          </span>
                          <span className="block break-words text-xs text-quiet">
                            {src.file && src.file !== src.title ? src.file : ""}
                            {src.start_line != null || src.end_line != null
                              ? ` lines ${src.start_line ?? 1}–${src.end_line ?? "?"}`
                              : ""}
                          </span>
                        </span>
                        {src.score != null && (
                          <span className="shrink-0 text-xs tabular-nums text-aura-slate" title="How well it matched, up to 1">
                            {Number(src.score).toFixed(2)}
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-aura-slate">No sources were used.</p>
                )}
              </div>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  )
}
