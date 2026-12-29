"use client"

import React, { useCallback, useEffect, useRef, useState } from "react"
import {
  Bug,
  Loader2,
  AlertCircle,
  ImageIcon,
  X,
  RefreshCw,
  LayoutGrid,
  BarChart3,
  ChevronRight,
  ChevronLeft,
  Clock,
  Search,
  User,
} from "lucide-react"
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
import { ErrorReportsPanel } from "@/components/features/dashboard/ErrorReportsPanel"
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
  chat_ai: "AURA Chat / AI",
  timetable: "Timetable",
  calendar: "Calendar",
  login_auth: "Login / Auth",
  performance: "Performance",
  ui_ux: "UI / Design",
  other: "Other",
}

const STATUS_META: Record<
  BugStatus,
  { label: string; accent: string; dot: string; bg: string; chartColor: string }
> = {
  open: {
    label: "Open",
    accent: "border-red-200",
    dot: "bg-destructive",
    bg: "bg-red-50/70",
    chartColor: "var(--destructive)",
  },
  in_progress: {
    label: "In Progress",
    accent: "border-blue-200",
    dot: "bg-chart-3",
    bg: "bg-aura-surface-subtle",
    chartColor: "var(--chart-3)",
  },
  resolved: {
    label: "Resolved",
    accent: "border-emerald-200",
    dot: "bg-chart-2",
    bg: "bg-emerald-50/70",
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
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose()
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [onClose])

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-overlay/40 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="relative max-h-[85vh] max-w-3xl overflow-hidden rounded-2xl border border-border bg-card"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="absolute right-3 top-3 rounded-full bg-overlay/30 p-1.5 text-aura-navy-soft hover:bg-red-600 hover:text-foreground transition-colors"
        >
          <X className="size-4" />
        </button>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={`/api/admin/bug-reports/${reportId}/screenshot`}
          alt={`Screenshot for bug report #${reportId}`}
          className="max-h-[85vh] w-full object-contain"
        />
      </div>
    </div>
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
    <div className={`rounded-xl border bg-aura-surface-subtle p-3.5 flex flex-col gap-2.5 ${selected ? "border-aura-cobalt" : "border-border"}`}>
      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onSelect(report.id)}
          aria-label={`Select report ${report.id}`}
          className="size-4 shrink-0 accent-theme-yellow"
        />
        <span className="rounded-full border border-aura-border-strong bg-aura-canvas px-2 py-0.5 text-[10px] font-medium text-aura-navy-soft">
          {categoryLabel(report.category)}
        </span>
        <span className="ml-auto text-[10px] text-aura-slate shrink-0 flex items-center gap-1">
          <Clock className="size-2.5" />
          {timeAgo(report.created_at)}
        </span>
      </div>

      <p
        className={`text-xs text-aura-navy-soft leading-relaxed whitespace-pre-wrap ${expanded ? "" : "line-clamp-4"}`}
      >
        {report.query_text}
      </p>
      {report.query_text.length > 160 && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="self-start text-[10px] text-aura-cobalt hover:underline"
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      )}

      {report.has_screenshot && (
        <button
          type="button"
          onClick={() => onViewScreenshot(report.id)}
          className="flex items-center gap-1.5 self-start rounded-lg border border-aura-border-strong bg-aura-canvas px-2.5 py-1.5 text-[10px] text-aura-navy-soft hover:border-aura-cobalt hover:text-aura-cobalt transition-colors"
        >
          <ImageIcon className="size-3" />
          View screenshot
        </button>
      )}

      <div className="flex items-center gap-1.5 text-[10px] text-aura-slate pt-1 border-t border-border mt-0.5">
        <User className="size-2.5" />
        <span className="font-mono truncate">{report.erp_id}</span>
        <span className="text-quiet">·</span>
        <span className="capitalize">{report.role}</span>
      </div>

      {report.resolved_by && report.status === "resolved" && (
        <div className="text-[10px] text-emerald-700/80">
          Resolved by {report.resolved_by}
          {report.resolved_at ? ` · ${timeAgo(report.resolved_at)}` : ""}
        </div>
      )}

      <div className="flex items-center justify-between gap-2 pt-1">
        <button
          type="button"
          disabled={!prevStatus || moving}
          onClick={() => prevStatus && onMove(report, prevStatus)}
          className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-[10px] text-aura-slate hover:bg-aura-surface-muted hover:text-foreground disabled:opacity-30 disabled:hover:bg-transparent transition-colors"
        >
          <ChevronLeft className="size-3" />
          {prevStatus ? STATUS_META[prevStatus].label : ""}
        </button>
        <button
          type="button"
          disabled={!nextStatus || moving}
          onClick={() => nextStatus && onMove(report, nextStatus)}
          className="flex items-center gap-1 rounded-lg bg-aura-surface-muted px-2.5 py-1.5 text-[10px] font-medium text-aura-navy-soft hover:bg-subtle-line disabled:opacity-30 transition-colors"
        >
          {moving ? (
            <Loader2 className="size-3 animate-spin" />
          ) : (
            <>
              {nextStatus ? STATUS_META[nextStatus].label : "Done"}
              <ChevronRight className="size-3" />
            </>
          )}
        </button>
      </div>
    </div>
  )
}

// ── Board view ───────────────────────────────────────────────────────────

function BoardSkeleton() {
  return (
    <div role="status" aria-label="Loading bug reports" className="grid grid-cols-1 gap-4 md:grid-cols-3">
      {STATUS_ORDER.map((status) => (
        <div key={status} className={`min-h-[200px] space-y-3 rounded-2xl border p-3.5 ${STATUS_META[status].accent} ${STATUS_META[status].bg}`}>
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
  const selectStyle = "rounded-lg border border-aura-border-strong bg-aura-surface-muted px-2.5 py-1.5 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt"
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1 sm:max-w-72">
          <Search aria-hidden className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-quiet" />
          <input
            type="search"
            aria-label="Search reports"
            placeholder="Search words or a person's ID"
            maxLength={200}
            value={filters.q}
            onChange={(e) => onFiltersChange({ q: e.target.value })}
            className={`${selectStyle} w-full pl-8`}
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
        <div className="text-center py-16 rounded-xl bg-aura-surface-subtle border border-border">
          <Bug className="size-6 mx-auto mb-2 text-quiet" />
          <p className="text-xs text-aura-slate">{filtered ? "No reports match these filters." : "No bug reports found."}</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {STATUS_ORDER.map((status) => {
            const meta = STATUS_META[status]
            const { reports: items, total } = board[status]
            return (
              <div
                key={status}
                className={`rounded-2xl border ${meta.accent} ${meta.bg} p-3.5 flex flex-col gap-3 min-h-[200px]`}
              >
                <div className="flex items-center justify-between px-1">
                  <div className="flex items-center gap-2">
                    {items.length > 0 ? (
                      <input
                        type="checkbox"
                        aria-label={`Select all shown in ${meta.label}`}
                        checked={items.every((r) => selected.has(r.id))}
                        onChange={() => onSelectColumn(status)}
                        className="size-4 accent-theme-yellow"
                      />
                    ) : null}
                    <span className={`size-2 rounded-full ${meta.dot}`} />
                    <h3 className="text-xs font-semibold text-aura-navy-soft">{meta.label}</h3>
                  </div>
                  <span className="rounded-full bg-aura-surface-subtle px-2 py-0.5 text-[10px] font-mono text-aura-slate">
                    {total}
                  </span>
                </div>
                <div className="flex flex-col gap-3 max-h-[70vh] overflow-y-auto pr-0.5">
                  {items.length === 0 ? (
                    <p className="text-[10px] text-quiet px-1">Nothing here.</p>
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
      <div className="text-center py-16 rounded-xl bg-aura-surface-subtle border border-border">
        <BarChart3 className="size-6 mx-auto mb-2 text-quiet" />
        <p className="text-xs text-aura-slate">No bug report data yet.</p>
      </div>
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
    "In Progress": c.in_progress,
    Resolved: c.resolved,
  }))

  const topCategory = stats.by_category[0]

  return (
    <div className="space-y-6">
      {/* Summary cards */}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <div className="rounded-xl bg-aura-surface-subtle border border-subtle-line p-4">
          <div className="text-xs text-aura-slate mb-1">Total Reports</div>
          <div className="text-2xl font-bold text-foreground">{stats.total}</div>
        </div>
        {STATUS_ORDER.map((s) => (
          <div
            key={s}
            className={`rounded-xl border p-4 ${STATUS_META[s].accent} ${STATUS_META[s].bg}`}
          >
            <div className="flex items-center gap-1.5 text-xs text-aura-slate mb-1">
              <span className={`size-1.5 rounded-full ${STATUS_META[s].dot}`} />
              {STATUS_META[s].label}
            </div>
            <div className="text-2xl font-bold text-foreground">{stats.by_status[s]}</div>
          </div>
        ))}
      </div>

      {topCategory && (
        <div className="rounded-xl border border-blue-200 bg-aura-surface-subtle p-4 text-xs text-aura-navy-soft">
          <span className="font-semibold text-aura-cobalt">{categoryLabel(topCategory.category)}</span>{" "}
          has the most bug reports overall ({topCategory.total} total — {topCategory.open} still open).
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-5">
        {/* Category breakdown */}
        <div className="lg:col-span-3 rounded-2xl border border-border bg-card p-5">
          <h3 className="text-sm font-semibold text-aura-navy-soft mb-4">Bugs by Category</h3>
          <div className="h-[320px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={barData} margin={{ top: 10, right: 10, bottom: 10, left: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" vertical={false} />
                <XAxis
                  dataKey="category"
                  stroke="var(--input)"
                  tick={{ fill: "var(--muted-foreground)", fontSize: 10 }}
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
                <Bar dataKey="In Progress" stackId="a" fill={STATUS_META.in_progress.chartColor} />
                <Bar dataKey="Resolved" stackId="a" fill={STATUS_META.resolved.chartColor} radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Status split */}
        <div className="lg:col-span-2 rounded-2xl border border-border bg-card p-5">
          <h3 className="text-sm font-semibold text-aura-navy-soft mb-4">Status Split</h3>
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
        <h3 className="text-sm font-semibold text-aura-navy-soft mb-4">Category Breakdown</h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-aura-slate border-b border-border">
                <th className="pb-2 font-medium">Category</th>
                <th className="pb-2 font-medium text-right">Open</th>
                <th className="pb-2 font-medium text-right">In Progress</th>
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
    <div className="rounded-2xl border border-border bg-card p-5 animate-in fade-in slide-in-from-bottom-4 duration-500">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="flex size-8 items-center justify-center rounded-lg bg-red-50 border border-red-200 text-destructive">
            <Bug className="size-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-aura-navy-soft">Bug Reports</h2>
            <p className="text-[10px] text-aura-slate">
              Triage and resolve bugs filed from the &quot;Report a Bug&quot; panel.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex rounded-lg border border-aura-border-strong bg-aura-canvas p-0.5">
            <button
              type="button"
              onClick={() => setTab("board")}
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                tab === "board" ? "bg-aura-surface-muted text-foreground" : "text-aura-slate hover:text-aura-navy-soft"
              }`}
            >
              <LayoutGrid className="size-3.5" />
              Board
            </button>
            <button
              type="button"
              onClick={() => setTab("stats")}
              className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                tab === "stats" ? "bg-aura-surface-muted text-foreground" : "text-aura-slate hover:text-aura-navy-soft"
              }`}
            >
              <BarChart3 className="size-3.5" />
              Statistics
            </button>
          </div>
          <button
            type="button"
            onClick={refresh}
            aria-label="Refresh"
            className="rounded-lg p-2 text-aura-slate hover:bg-aura-surface-muted hover:text-foreground transition-colors"
          >
            <RefreshCw className={`size-3.5 ${loadingReports || loadingStats ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {error && (
        <div className="mb-4 flex items-center gap-2 rounded-xl border border-red-200 bg-red-50/70 p-3 text-xs text-destructive">
          <AlertCircle className="size-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {tab === "board" && selected.size > 0 ? (
        <div role="group" aria-label="Selected reports" className="sticky top-2 z-10 mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-aura-cobalt bg-card p-2.5 text-xs shadow-md">
          <span className="px-1 font-semibold text-aura-navy-soft" aria-live="polite">{selected.size} selected</span>
          <span className="text-aura-slate">Move to</span>
          {STATUS_ORDER.map((status) => (
            <button
              key={status}
              type="button"
              disabled={movingSelected || selected.size > MOVE_AT_ONCE}
              onClick={() => void moveSelected(status)}
              className="rounded-lg border border-border px-2.5 py-1.5 font-medium text-aura-navy-soft hover:bg-aura-surface-muted disabled:opacity-40"
            >
              {STATUS_META[status].label}
            </button>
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
    </>
  )
}
