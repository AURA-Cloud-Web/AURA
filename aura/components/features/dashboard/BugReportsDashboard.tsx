"use client"

import React, { useCallback, useEffect, useRef, useState } from "react"
import { Loader2, ImageIcon, X, RefreshCw, ChevronRight, ChevronLeft, Search } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
  Cell,
  PieChart,
  Pie,
} from "recharts"
import { CalendarFailuresPanel } from "@/components/features/dashboard/CalendarFailuresPanel"
import { ErrorReportsPanel } from "@/components/features/dashboard/ErrorReportsPanel"
import { ErrorNotice, SectionHeading, Stats } from "@/components/ui/aura-primitives"
import { inputClass } from "@/components/ui/fields"
import { humanize } from "@/lib/labels"
import { LoadMore } from "@/components/ui/load-more"
import { appendPage } from "@/lib/api/paging"
import { formatDay } from "@/lib/format"
import { toastError, toastSuccess, getErrorMessage } from "@/lib/toast"

// ── Types ────────────────────────────────────────────────────────────────

type BugStatus = "open" | "in_progress" | "resolved"

interface BugReport {
  id: number
  erp_id: string
  role: string
  query_text: string
  has_screenshot: boolean
  category: string
  status: BugStatus
  created_at: string
  updated_at: string | null
  resolved_at: string | null
  resolved_by: string | null
}

interface CategoryStat {
  category: string
  open: number
  in_progress: number
  resolved: number
  total: number
}

interface BugStats {
  total: number
  by_status: { open: number; in_progress: number; resolved: number }
  by_category: CategoryStat[]
}

// Keep in sync with server/api/schemas.py BUG_CATEGORIES.
const CATEGORY_LABELS: Record<string, string> = {
  chat_ai: "Chat",
  timetable: "Timetable",
  calendar: "Calendar",
  login_auth: "Signing in",
  performance: "Speed",
  ui_ux: "Design",
  other: "Other",
}

const STATUS_META: Record<
  BugStatus,
  { label: string; dot: string; chartColor: string }
> = {
  open: {
    label: "Open",
    dot: "bg-destructive",
    chartColor: "var(--destructive)",
  },
  in_progress: {
    label: "In progress",
    dot: "bg-chart-3",
    chartColor: "var(--chart-3)",
  },
  resolved: {
    label: "Resolved",
    dot: "bg-chart-2",
    chartColor: "var(--chart-2)",
  },
}

const STATUS_ORDER: BugStatus[] = ["open", "in_progress", "resolved"]

/** Reports of one status: the ones loaded so far, and how many there are. */
interface Column {
  reports: BugReport[]
  total: number
}
type Board = Record<BugStatus, Column>

const PAGE_SIZE = 20
/** The server takes no more than this in one move. */
const MOVE_AT_ONCE = 100

const NO_FILTERS = { q: "", category: "", role: "", days: "" }
type Filters = typeof NO_FILTERS

async function fetchColumn(status: BugStatus, filters: Filters, offset: number): Promise<Column> {
  const qs = new URLSearchParams({ status, limit: String(PAGE_SIZE), offset: String(offset) })
  for (const [name, value] of Object.entries(filters)) {
    if (value.trim()) qs.set(name, value.trim())
  }
  const res = await fetch(`/api/admin/bug-reports?${qs.toString()}`, { cache: "no-store" })
  const data = await res.json()
  if (!res.ok) throw new Error(data.error || "Failed to load bug reports")
  return { reports: data.reports ?? [], total: data.total ?? 0 }
}

/** Moves a report to the top of another column, so the board answers at once. */
function moveReport(board: Board, report: BugReport, to: BugStatus): Board {
  const from = board[report.status]
  const target = board[to]
  return {
    ...board,
    [report.status]: { reports: from.reports.filter((r) => r.id !== report.id), total: from.total - 1 },
    [to]: { reports: [{ ...report, status: to }, ...target.reports], total: target.total + 1 },
  }
}

function timeAgo(iso: string): string {
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return ""
  const diffMs = Date.now() - then
  const mins = Math.floor(diffMs / 60000)
  if (mins < 1) return "just now"
  if (mins < 60) return `${mins}m ago`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  if (days < 30) return `${days}d ago`
  return formatDay(iso)
}

function categoryLabel(cat: string): string {
  return CATEGORY_LABELS[cat] ?? cat
}

// ── Screenshot lightbox ─────────────────────────────────────────────────

function ScreenshotModal({ reportId, onClose }: { reportId: number; onClose: () => void }) {
  return (
    <Dialog
      label={`Screenshot for bug report #${reportId}`}
      onClose={onClose}
      className="m-auto max-h-[85dvh] w-fit max-w-[min(48rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border border-border"
    >
      <button
        type="button"
        onClick={onClose}
        aria-label="Close"
        className="absolute right-3 top-3 rounded-full bg-card/90 p-1.5 text-aura-navy ring-1 ring-border hover:bg-muted transition-colors"
      >
        <X className="size-4" />
      </button>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={`/api/admin/bug-reports/${reportId}/screenshot`}
        alt={`Screenshot for bug report #${reportId}`}
        className="max-h-[85dvh] min-h-24 w-full object-contain"
      />
    </Dialog>
  )
}

// ── Bug card ─────────────────────────────────────────────────────────────

function BugCard({
  report,
  onMove,
  onViewScreenshot,
  moving,
  selected,
  onSelect,
}: {
  selected: boolean
  onSelect: (id: number) => void
  report: BugReport
  onMove: (report: BugReport, status: BugStatus) => void
  onViewScreenshot: (id: number) => void
  moving: boolean
}) {
  const [expanded, setExpanded] = useState(false)
  const currentIdx = STATUS_ORDER.indexOf(report.status)
  const prevStatus = currentIdx > 0 ? STATUS_ORDER[currentIdx - 1] : null
  const nextStatus = currentIdx < STATUS_ORDER.length - 1 ? STATUS_ORDER[currentIdx + 1] : null

  return (
    <div className={`flex flex-col gap-2.5 rounded-xl border bg-card p-3.5 ${selected ? "border-aura-cobalt" : "border-border"}`}>
      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onSelect(report.id)}
          aria-label={`Select report ${report.id}`}
          className="size-4 shrink-0 accent-theme-yellow"
        />
        <span className="text-xs font-semibold text-foreground">
          {categoryLabel(report.category)}
        </span>
        <span className="ml-auto text-2xs text-aura-slate shrink-0 flex items-center gap-1">
          {timeAgo(report.created_at)}
        </span>
      </div>

      <p
        className={`whitespace-pre-wrap text-sm leading-relaxed text-aura-navy-soft [overflow-wrap:anywhere] ${expanded ? "" : "line-clamp-4"}`}
      >
        {report.query_text}
      </p>
      {report.query_text.length > 160 && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="self-start text-2xs text-aura-cobalt hover:underline"
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      )}

      {report.has_screenshot && (
        <Button variant="outline" size="sm" className="self-start"
          onClick={() => onViewScreenshot(report.id)}
         
        >
          <ImageIcon className="size-3" />
          View screenshot
        </Button>
      )}

      <p className="text-xs text-quiet">
        {humanize(report.role)} {report.erp_id}
        {report.resolved_by && report.status === "resolved"
          ? `, resolved by ${report.resolved_by}${report.resolved_at ? ` ${timeAgo(report.resolved_at)}` : ""}`
          : ""}
      </p>

      <div className="flex items-center justify-between gap-2 border-t border-border pt-2">
        {prevStatus ? (
          <Button variant="ghost" size="sm" disabled={moving} onClick={() => onMove(report, prevStatus)} className="-ml-2">
            <ChevronLeft aria-hidden="true" /> {STATUS_META[prevStatus].label}
          </Button>
        ) : <span />}
        {nextStatus ? (
          <Button variant="ghost" size="sm" disabled={moving} onClick={() => onMove(report, nextStatus)} className="-mr-2">
            {STATUS_META[nextStatus].label}
            {moving ? <Loader2 className="animate-spin" aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

// ── Board view ───────────────────────────────────────────────────────────

function BoardSkeleton() {
  return (
    <div role="status" aria-label="Loading bug reports" className="grid grid-cols-1 gap-4 md:grid-cols-3">
      {STATUS_ORDER.map((status) => (
        <div key={status} className="min-h-[200px] space-y-3 rounded-2xl bg-muted p-3">
          <div className="h-4 w-24 animate-pulse rounded bg-aura-surface-muted motion-reduce:animate-none" />
          {[0, 1].map((card) => (
            <div key={card} className="h-36 animate-pulse rounded-xl border border-border bg-aura-surface-subtle motion-reduce:animate-none" />
          ))}
        </div>
      ))}
    </div>
  )
}

function BoardView({
  board,
  loading,
  loadingMore,
  onLoadMore,
  movingId,
  onMove,
  onViewScreenshot,
  filters,
  onFiltersChange,
  selected,
  onSelect,
  onSelectColumn,
}: {
  filters: Filters
  onFiltersChange: (change: Partial<Filters>) => void
  selected: ReadonlySet<number>
  onSelect: (id: number) => void
  onSelectColumn: (status: BugStatus) => void
  board: Board | null
  loading: boolean
  loadingMore: BugStatus | null
  onLoadMore: (status: BugStatus) => void
  movingId: number | null
  onMove: (report: BugReport, status: BugStatus) => void
  onViewScreenshot: (id: number) => void
}) {
  const filtered = Object.values(filters).some((value) => value.trim())
  const selectStyle = `${inputClass} sm:w-auto`
  return (
    <>
      <div className="mb-5 grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
        <div className="relative col-span-2 min-w-56 flex-1">
          <Search aria-hidden className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-quiet" />
          <input
            type="search"
            aria-label="Search reports"
            placeholder="Search words or a person's ID"
            maxLength={200}
            value={filters.q}
            onChange={(e) => onFiltersChange({ q: e.target.value })}
            className={`${inputClass} pl-9`}
          />
        </div>
        <select
          aria-label="Report category"
          value={filters.category}
          onChange={(e) => onFiltersChange({ category: e.target.value })}
          className={selectStyle}
        >
          <option value="">All categories</option>
          {Object.entries(CATEGORY_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select aria-label="Reported by" value={filters.role} onChange={(e) => onFiltersChange({ role: e.target.value })} className={selectStyle}>
          <option value="">Everyone</option>
          <option value="student">Students</option>
          <option value="faculty">Faculty</option>
          <option value="admin">Admins</option>
        </select>
        <select aria-label="Reported in" value={filters.days} onChange={(e) => onFiltersChange({ days: e.target.value })} className={selectStyle}>
          <option value="">Any time</option>
          <option value="1">Last 24 hours</option>
          <option value="7">Last 7 days</option>
          <option value="30">Last 30 days</option>
        </select>
        {filtered ? (
          <button type="button" onClick={() => onFiltersChange(NO_FILTERS)} className="px-1 text-xs font-medium text-aura-cobalt hover:underline">
            Clear filters
          </button>
        ) : null}
      </div>

      {loading ? (
        <BoardSkeleton />
      ) : !board || STATUS_ORDER.every((status) => board[status].total === 0) ? (
        <p className="rounded-xl bg-muted px-4 py-12 text-center text-sm text-aura-slate">{filtered ? "No reports match these filters." : "No bug reports found."}</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {STATUS_ORDER.map((status) => {
            const meta = STATUS_META[status]
            const { reports: items, total } = board[status]
            return (
              <div
                key={status}
                className="flex flex-col gap-3 rounded-2xl bg-muted p-3 md:min-h-[200px]"
              >
                <div className="flex items-center justify-between px-1">
                  <div className="flex items-center gap-2">
                    {items.length > 0 ? (
                      <input
                        type="checkbox"
                        aria-label={`Select all shown in ${meta.label}`}
                        checked={items.every((r) => selected.has(r.id))}
                        onChange={() => onSelectColumn(status)}
                        className="size-4 accent-primary"
                      />
                    ) : null}
                    <span className={`size-2 rounded-full ${meta.dot}`} />
                    <h3 className="text-base font-semibold tracking-tight text-foreground">{meta.label}</h3>
                  </div>
                  <span className="text-sm tabular-nums text-aura-slate">
                    {total}
                  </span>
                </div>
                <div className="flex flex-col gap-3 max-h-[70vh] overflow-y-auto pr-0.5">
                  {items.length === 0 ? (
                    <p className="text-2xs text-quiet px-1">Nothing here.</p>
                  ) : (
                    items.map((r) => (
                      <BugCard
                        key={r.id}
                        report={r}
                        onMove={onMove}
                        onViewScreenshot={onViewScreenshot}
                        moving={movingId === r.id}
                        selected={selected.has(r.id)}
                        onSelect={onSelect}
                      />
                    ))
                  )}
                  {items.length < total && (
                    <LoadMore loading={loadingMore === status} onClick={() => onLoadMore(status)}>
                      Load more ({total - items.length} left)
                    </LoadMore>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
    </>
  )
}

// ── Statistics view ──────────────────────────────────────────────────────

function StatsView({ stats, loading }: { stats: BugStats | null; loading: boolean }) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-20 text-aura-slate">
        <Loader2 className="size-6 animate-spin" />
      </div>
    )
  }

  if (!stats || stats.total === 0) {
    return (
      <p className="rounded-xl bg-muted px-4 py-12 text-center text-sm text-aura-slate">No bug report data yet.</p>
    )
  }

  const pieData = STATUS_ORDER.map((s) => ({
    name: STATUS_META[s].label,
    value: stats.by_status[s],
    color: STATUS_META[s].chartColor,
  })).filter((d) => d.value > 0)

  const barData = stats.by_category.map((c) => ({
    category: categoryLabel(c.category),
    Open: c.open,
    "In progress": c.in_progress,
    Resolved: c.resolved,
  }))

  const topCategory = stats.by_category[0]

  return (
    <div className="space-y-6">
      <Stats
        items={[
          { label: "All reports", value: stats.total },
          ...STATUS_ORDER.map((status) => ({ label: STATUS_META[status].label, value: stats.by_status[status] })),
        ]}
      />

      {topCategory && (
        <p className="text-sm text-aura-slate">
          Most reports are about <span className="font-semibold text-foreground">{categoryLabel(topCategory.category).toLowerCase()}</span>:{" "}
          {topCategory.total} in all, {topCategory.open} still open.
        </p>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        {/* Category breakdown */}
        <div className="lg:col-span-3 rounded-2xl border border-border bg-card p-5">
          <h3 className="text-base font-semibold tracking-tight text-foreground mb-4">By category</h3>
          <div className="h-[320px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={barData} margin={{ top: 10, right: 10, bottom: 10, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis
                  dataKey="category"
                  stroke="var(--input)"
                  tick={{ fill: "var(--muted-foreground)", fontSize: 11 }}
                  interval={0}
                  angle={-25}
                  textAnchor="end"
                  height={60}
                />
                <YAxis stroke="var(--input)" tick={{ fill: "var(--muted-foreground)", fontSize: 11 }} allowDecimals={false} />
                <Tooltip
                  contentStyle={{
                    background: "var(--popover)",
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    fontSize: 11,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="Open" stackId="a" fill={STATUS_META.open.chartColor} />
                <Bar dataKey="In progress" stackId="a" fill={STATUS_META.in_progress.chartColor} />
                <Bar dataKey="Resolved" stackId="a" fill={STATUS_META.resolved.chartColor} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Status split */}
        <div className="lg:col-span-2 rounded-2xl border border-border bg-card p-5">
          <h3 className="text-base font-semibold tracking-tight text-foreground mb-4">By status</h3>
          <div className="h-[320px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={pieData}
                  dataKey="value"
                  nameKey="name"
                  innerRadius={55}
                  outerRadius={90}
                  paddingAngle={2}
                >
                  {pieData.map((entry) => (
                    <Cell key={entry.name} fill={entry.color} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{
                    background: "var(--popover)",
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    fontSize: 11,
                  }}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Category table */}
      <div className="rounded-2xl border border-border bg-card p-5">
        <h3 className="text-base font-semibold tracking-tight text-foreground mb-4">All numbers</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs [&_td+td]:pl-2 sm:[&_td+td]:pl-3 [&_th]:align-bottom [&_th+th]:pl-2 sm:[&_th+th]:pl-3">
            <thead>
              <tr className="text-left text-aura-slate border-b border-border">
                <th className="pb-2 font-medium">Category</th>
                <th className="pb-2 font-medium text-right">Open</th>
                <th className="pb-2 font-medium text-right">In progress</th>
                <th className="pb-2 font-medium text-right">Resolved</th>
                <th className="pb-2 font-medium text-right">Total</th>
              </tr>
            </thead>
            <tbody>
              {stats.by_category.map((c) => (
                <tr key={c.category} className="border-b border-border/40 last:border-0">
                  <td className="py-2 text-aura-navy-soft">{categoryLabel(c.category)}</td>
                  <td className="py-2 text-right text-destructive">{c.open}</td>
                  <td className="py-2 text-right text-aura-cobalt">{c.in_progress}</td>
                  <td className="py-2 text-right text-emerald-700">{c.resolved}</td>
                  <td className="py-2 text-right font-semibold text-foreground">{c.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

// ── Root component ──────────────────────────────────────────────────────

export function BugReportsDashboard() {
  const [tab, setTab] = useState<"board" | "stats">("board")
  const [board, setBoard] = useState<Board | null>(null)
  const [loadingMore, setLoadingMore] = useState<BugStatus | null>(null)
  const [loadingReports, setLoadingReports] = useState(false)
  const [stats, setStats] = useState<BugStats | null>(null)
  const [loadingStats, setLoadingStats] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [filters, setFilters] = useState(NO_FILTERS)
  // What the board shows. Words follow a moment after the last letter.
  const [applied, setApplied] = useState(NO_FILTERS)
  const [selected, setSelected] = useState<ReadonlySet<number>>(new Set())
  const [movingSelected, setMovingSelected] = useState(false)
  const [movingId, setMovingId] = useState<number | null>(null)
  const [screenshotId, setScreenshotId] = useState<number | null>(null)

  // Answers for a filter that has changed since are dropped.
  const loadId = useRef(0)

  const fetchReports = useCallback(async () => {
    const load = ++loadId.current
    setSelected(new Set())
    setLoadingReports(true)
    setError(null)
    try {
      const [open, in_progress, resolved] = await Promise.all(
        STATUS_ORDER.map((status) => fetchColumn(status, applied, 0)),
      )
      if (load === loadId.current) setBoard({ open, in_progress, resolved })
    } catch (err) {
      if (load !== loadId.current) return
      const msg = getErrorMessage(err, "Failed to load bug reports.")
      setError(msg)
      toastError(msg)
    } finally {
      if (load === loadId.current) setLoadingReports(false)
    }
  }, [applied])

  const loadMore = async (status: BugStatus) => {
    if (!board) return
    const load = loadId.current
    setLoadingMore(status)
    try {
      const page = await fetchColumn(status, applied, board[status].reports.length)
      if (load !== loadId.current) return
      setBoard((prev) => prev && {
        ...prev,
        [status]: { reports: appendPage(prev[status].reports, page.reports, (r) => r.id), total: page.total },
      })
    } catch (err) {
      toastError(getErrorMessage(err, "Failed to load more bug reports."))
    } finally {
      setLoadingMore(null)
    }
  }

  const fetchStats = useCallback(async () => {
    setLoadingStats(true)
    try {
      const res = await fetch(`/api/admin/bug-reports/stats`, { cache: "no-store" })
      const data = await res.json()
      if (!res.ok) throw new Error(data.error || "Failed to load statistics")
      setStats(data)
    } catch (err) {
      toastError(getErrorMessage(err, "Failed to load bug statistics."))
    } finally {
      setLoadingStats(false)
    }
  }, [])

  useEffect(() => {
    fetchReports()
  }, [fetchReports])

  useEffect(() => {
    if (filters === applied) return
    const timer = setTimeout(() => setApplied(filters), filters.q === applied.q ? 0 : 300)
    return () => clearTimeout(timer)
  }, [filters, applied])

  const toggle = (ids: number[], on: boolean) => setSelected((prev) => {
    const next = new Set(prev)
    for (const id of ids) {
      if (on) next.add(id)
      else next.delete(id)
    }
    return next
  })

  const moveSelected = async (status: BugStatus) => {
    setMovingSelected(true)
    try {
      const ids = [...selected]
      const res = await fetch("/api/admin/bug-reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, status }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.error || "Failed to move the reports")
      toastSuccess(`${data.moved.length} moved to ${STATUS_META[status].label}`)
      if (stats) fetchStats()
      await fetchReports()
    } catch (err) {
      toastError(getErrorMessage(err, "Failed to move the reports."))
    } finally {
      setMovingSelected(false)
    }
  }

  useEffect(() => {
    if (tab === "stats") fetchStats()
  }, [tab, fetchStats])

  const handleMove = async (report: BugReport, status: BugStatus) => {
    const { id } = report
    setMovingId(id)
    // Optimistic update so the board feels instant.
    setBoard((prev) => prev && moveReport(prev, report, status))
    try {
      const res = await fetch(`/api/admin/bug-reports/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.error || "Failed to update status")
      setBoard((prev) => prev && {
        ...prev,
        [status]: { ...prev[status], reports: prev[status].reports.map((r) => (r.id === id ? { ...r, ...data } : r)) },
      })
      toastSuccess(`Moved to ${STATUS_META[status].label}`)
      if (tab === "stats" || stats) fetchStats()
    } catch (err) {
      setBoard((prev) => prev && moveReport(prev, { ...report, status }, report.status))
      toastError(getErrorMessage(err, "Failed to update bug report."))
    } finally {
      setMovingId(null)
    }
  }

  const refresh = () => {
    fetchReports()
    if (tab === "stats") fetchStats()
  }

  return (
    <>
    <div className="rounded-2xl border border-border bg-card p-5">
      <SectionHeading
        title="Bug reports"
        subtitle="What people sent with “Report a bug”."
        className="mb-5"
        action={
          <div className="flex items-center gap-2">
            <div role="group" aria-label="View" className="flex rounded-lg bg-muted p-1">
              {(["board", "stats"] as const).map((name) => (
                <button
                  key={name}
                  type="button"
                  aria-pressed={tab === name}
                  onClick={() => setTab(name)}
                  className={`rounded-md px-3 py-1 text-sm font-medium transition-colors ${
                    tab === name ? "bg-card text-foreground shadow-sm" : "text-aura-slate hover:text-foreground"
                  }`}
                >
                  {name === "board" ? "Board" : "Statistics"}
                </button>
              ))}
            </div>
            <Button variant="ghost" size="icon" onClick={refresh} aria-label="Refresh">
              <RefreshCw className={loadingReports || loadingStats ? "animate-spin" : ""} aria-hidden="true" />
            </Button>
          </div>
        }
      />

      {error && <ErrorNotice className="mb-4">{error}</ErrorNotice>}

      {tab === "board" && selected.size > 0 ? (
        <div role="group" aria-label="Selected reports" className="sticky top-2 z-10 mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-aura-cobalt bg-card p-2.5 text-xs shadow-md">
          <span className="px-1 font-semibold text-aura-navy-soft" aria-live="polite">{selected.size} selected</span>
          <span className="text-aura-slate">Move to</span>
          {STATUS_ORDER.map((status) => (
            <Button variant="outline" size="sm"
              key={status}
              disabled={movingSelected || selected.size > MOVE_AT_ONCE}
              onClick={() => void moveSelected(status)}
             
            >
              {STATUS_META[status].label}
            </Button>
          ))}
          {selected.size > MOVE_AT_ONCE ? <span className="text-aura-slate">Up to {MOVE_AT_ONCE} at a time.</span> : null}
          <button type="button" onClick={() => setSelected(new Set())} className="ml-auto px-1.5 py-1 text-aura-slate hover:text-foreground">
            Clear
          </button>
        </div>
      ) : null}

      {tab === "board" ? (
        <BoardView
          board={board}
          loading={loadingReports}
          loadingMore={loadingMore}
          onLoadMore={(status) => void loadMore(status)}
          movingId={movingId}
          onMove={handleMove}
          onViewScreenshot={setScreenshotId}
          filters={filters}
          onFiltersChange={(change) => setFilters((prev) => ({ ...prev, ...change }))}
          selected={selected}
          onSelect={(id) => toggle([id], !selected.has(id))}
          onSelectColumn={(status) => {
            const ids = board?.[status].reports.map((r) => r.id) ?? []
            toggle(ids, !ids.every((id) => selected.has(id)))
          }}
        />
      ) : (
        <StatsView stats={stats} loading={loadingStats} />
      )}

      {screenshotId !== null && (
        <ScreenshotModal reportId={screenshotId} onClose={() => setScreenshotId(null)} />
      )}
    </div>
    <ErrorReportsPanel />
    <CalendarFailuresPanel />
    </>
  )
}
