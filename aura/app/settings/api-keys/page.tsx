"use client"

import { useEffect, useMemo, useState } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Cpu,
  ExternalLink,
  Gauge,
  KeyRound,
  Layers,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Star,
  Trash2,
} from "lucide-react"

import { useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmKeyEntry, LlmKeyStatus, LlmProvider, LlmQuota } from "@/lib/llm-keys-types"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"

interface ProviderMeta {
  id: LlmProvider
  name: string
  tagline: string
  placeholder: string
  getKeyUrl: string
  getKeyLabel: string
  accentBg: string
  accentText: string
  accentBorder: string
}

const PROVIDERS: ProviderMeta[] = [
  {
    id: "groq",
    name: "Groq",
    tagline: "Recommended first · Fast planning & answers with automatic multi-key failover.",
    placeholder: "gsk_…",
    getKeyUrl: "https://console.groq.com/keys",
    getKeyLabel: "Get a Groq key",
    accentBg: "bg-[#EFF6FF]",
    accentText: "text-[#1D4ED8]",
    accentBorder: "border-blue-200/80",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    tagline: "Use on its own or alongside Groq — preferred for final answers when both are set.",
    placeholder: "AIza…",
    getKeyUrl: "https://aistudio.google.com/apikey",
    getKeyLabel: "Get a Gemini key",
    accentBg: "bg-indigo-50",
    accentText: "text-indigo-700",
    accentBorder: "border-indigo-200/80",
  },
]

function formatCompactNumber(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "0"
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(value >= 10_000_000 ? 1 : 2)}M`
  if (value >= 1_000) return `${(value / 1_000).toFixed(value >= 100_000 ? 0 : 1)}K`
  return value.toLocaleString("en-IN")
}

function formatRelativeTime(iso: string | null): string {
  if (!iso) return "Never used"
  const ts = Date.parse(iso)
  if (Number.isNaN(ts)) return "Recently"
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000))
  if (diffSec < 60) return "Just now"
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`
  return `${Math.floor(diffSec / 86400)}d ago`
}

function QuotaTile({ quota }: { quota: LlmQuota }) {
  if (quota.limit === null) {
    return (
      <SurfaceCard padding="sm" className="flex flex-col justify-between">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#64748B]">
            Daily Question Limit
          </span>
          <span className="inline-flex size-7 items-center justify-center rounded-lg bg-emerald-50 text-[#059669]">
            <Gauge className="size-3.5" />
          </span>
        </div>
        <p className="mt-2 text-base font-bold text-[#172554]">Unlimited</p>
        <p className="mt-1 text-[11px] leading-snug text-[#64748B]">
          No daily question limit applies to your account.
        </p>
      </SurfaceCard>
    )
  }

  const remaining = quota.remaining ?? quota.limit
  const limit = Math.max(1, quota.limit)
  const used = Math.max(0, limit - remaining)
  const pct = Math.min(100, Math.round((remaining / limit) * 100))
  const { noKey, ownKey } = quota.limits
  const showsUpgradeHint = !quota.ownKey && noKey !== null && ownKey !== null && ownKey > noKey

  return (
    <SurfaceCard padding="sm" className="flex flex-col justify-between border-blue-200/80 bg-[#EFF6FF]/50">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#1D4ED8]">
          Daily Question Quota
        </span>
        <StatusPill tone={remaining === 0 ? "warning" : "blue"}>
          {quota.ownKey ? "BYOK Tier" : "Standard"}
        </StatusPill>
      </div>
      <div className="mt-1.5">
        <p className="text-sm font-bold text-[#172554]">
          {remaining} of {quota.limit} questions left today
        </p>
        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-blue-100">
          <div
            className="h-full rounded-full bg-[#2563EB] transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>
      <p className="mt-1.5 text-[11px] leading-snug text-[#475569]">
        {showsUpgradeHint
          ? `Add a key to raise from ${noKey} to ${ownKey}. Resets at 5:30 AM IST (00:00 UTC).`
          : `${used} used · Resets at 5:30 AM IST (00:00 UTC).`}
      </p>
    </SurfaceCard>
  )
}

interface ProviderPanelProps {
  meta: ProviderMeta
  status: LlmKeyStatus
  entries: LlmKeyEntry[]
  disabled: boolean
  busy: boolean
  busyKeyId: string | null
  onSavePrimary: (
    provider: LlmProvider,
    apiKey: string,
    label?: string,
    dailyTokenLimit?: number,
  ) => Promise<boolean>
  onAddEntry: (
    provider: LlmProvider,
    apiKey: string,
    options?: { label?: string; dailyTokenLimit?: number },
  ) => Promise<boolean>
  onUpdateEntry: (
    provider: LlmProvider,
    keyId: string,
    patch: {
      label?: string
      isActive?: boolean
      isPrimary?: boolean
      dailyTokenLimit?: number
      clearDailyLimit?: boolean
    },
  ) => Promise<void>
  onRemoveEntry: (provider: LlmProvider, keyId: string) => Promise<void>
  onRemoveAll: (provider: LlmProvider) => Promise<void>
  feedback: { kind: "success" | "warning" | "error"; text: string } | null
}

function ProviderPanel({
  meta,
  status,
  entries,
  disabled,
  busy,
  busyKeyId,
  onSavePrimary,
  onAddEntry,
  onUpdateEntry,
  onRemoveEntry,
  onRemoveAll,
  feedback,
}: ProviderPanelProps) {
  const [apiKey, setApiKey] = useState("")
  const [label, setLabel] = useState("")
  const [limitInput, setLimitInput] = useState("")
  const [showOptions, setShowOptions] = useState(false)
  const [editingLimitId, setEditingLimitId] = useState<string | null>(null)
  const [editingLimitValue, setEditingLimitValue] = useState("")

  const trimmed = apiKey.trim()
  const canSubmit = !disabled && !busy && trimmed.length >= 16
  const hasEntries = entries.length > 0
  const activeCount = entries.filter((e) => e.isActive).length

  const parsedLimit = useMemo(() => {
    const num = Number(limitInput.replace(/,/g, "").trim())
    return Number.isFinite(num) && num > 0 ? Math.floor(num) : undefined
  }, [limitInput])

  const handlePrimarySubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return
    const ok = await onSavePrimary(meta.id, trimmed, label.trim() || undefined, parsedLimit)
    if (ok) {
      setApiKey("")
      setLabel("")
      setLimitInput("")
    }
  }

  const handleAddAnother = async () => {
    if (!canSubmit) return
    const ok = await onAddEntry(meta.id, trimmed, {
      label: label.trim() || undefined,
      dailyTokenLimit: parsedLimit,
    })
    if (ok) {
      setApiKey("")
      setLabel("")
      setLimitInput("")
    }
  }

  const handleSaveEntryLimit = async (entryId: string) => {
    const clean = editingLimitValue.replace(/,/g, "").trim()
    if (!clean) {
      await onUpdateEntry(meta.id, entryId, { clearDailyLimit: true })
    } else {
      const val = Number(clean)
      if (Number.isFinite(val) && val > 0) {
        await onUpdateEntry(meta.id, entryId, { dailyTokenLimit: Math.floor(val) })
      }
    }
    setEditingLimitId(null)
    setEditingLimitValue("")
  }

  return (
    <section className="flex flex-col justify-between gap-3.5 rounded-2xl border border-[#E2E8F0] bg-white p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04),0_8px_24px_-16px_rgba(23,37,84,0.08)]">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex size-7 items-center justify-center rounded-lg border ${meta.accentBg} ${meta.accentText} ${meta.accentBorder}`}
            >
              <Cpu className="size-3.5" />
            </span>
            <h2 className="text-sm font-bold text-[#172554]">{meta.name}</h2>
            {status.set ? (
              <StatusPill tone="success">
                <CheckCircle2 className="size-3" />
                Saved ····{status.hint}
              </StatusPill>
            ) : (
              <StatusPill tone="neutral">Not configured</StatusPill>
            )}
            {entries.length > 1 && (
              <StatusPill tone="blue">
                {activeCount}/{entries.length} active
              </StatusPill>
            )}
          </div>
          <p className="mt-1 text-xs leading-relaxed text-[#64748B]">{meta.tagline}</p>
        </div>
        <a
          href={meta.getKeyUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-2.5 py-1.5 text-[11px] font-semibold text-[#2563EB] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF]"
        >
          {meta.getKeyLabel}
          <ExternalLink className="size-3" />
        </a>
      </div>

      {/* Saved Keys & Per-Key Token Usage List */}
      {hasEntries ? (
        <div className="max-h-[220px] space-y-2 overflow-y-auto pr-0.5">
          {entries.map((entry) => {
            const isRowBusy = busyKeyId === entry.id || busy
            const limitPct =
              entry.dailyTokenLimit && entry.dailyTokenLimit > 0
                ? Math.min(100, Math.round((entry.todayTokens / entry.dailyTokenLimit) * 100))
                : null

            return (
              <div
                key={entry.id}
                className={`rounded-xl border px-3 py-2.5 transition-colors ${
                  entry.isActive
                    ? "border-[#E2E8F0] bg-[#F8FAFC]"
                    : "border-slate-200/80 bg-slate-50/70 opacity-75"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate text-xs font-semibold text-[#172554]">
                      {entry.label || "Primary key"}
                    </span>
                    <code className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-[#475569] ring-1 ring-slate-200/80">
                      ····{entry.hint}
                    </code>
                    {entry.isPrimary && entry.isActive && (
                      <span className="rounded-full bg-[#EFF6FF] px-1.5 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">
                        Primary
                      </span>
                    )}
                    {!entry.isActive && (
                      <span className="rounded-full bg-slate-200/70 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                        Paused
                      </span>
                    )}
                    {entry.lastError && (
                      <span
                        title={entry.lastError}
                        className="rounded-full bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-[#D97706] ring-1 ring-amber-200/80"
                      >
                        {entry.lastError}
                      </span>
                    )}
                  </div>

                  {/* Per-Key Quick Controls */}
                  <div className="flex items-center gap-1">
                    {!entry.isPrimary && entries.length > 1 && (
                      <button
                        type="button"
                        disabled={isRowBusy}
                        onClick={() => void onUpdateEntry(meta.id, entry.id, { isPrimary: true })}
                        title="Set as primary key"
                        className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2 py-1 text-[11px] font-medium text-[#475569] transition-colors hover:border-[#93C5FD] hover:text-[#1D4ED8] disabled:opacity-40"
                      >
                        <Star className="size-3" />
                        Primary
                      </button>
                    )}
                    {entries.length > 1 && (
                      <button
                        type="button"
                        disabled={isRowBusy}
                        onClick={() =>
                          void onUpdateEntry(meta.id, entry.id, { isActive: !entry.isActive })
                        }
                        title={entry.isActive ? "Pause key" : "Resume key"}
                        className="inline-flex items-center justify-center rounded-lg border border-[#E2E8F0] bg-white p-1 text-[#475569] transition-colors hover:border-[#93C5FD] hover:text-[#1D4ED8] disabled:opacity-40"
                      >
                        {entry.isActive ? <Pause className="size-3" /> : <Play className="size-3" />}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={isRowBusy}
                      onClick={() => {
                        setEditingLimitId(editingLimitId === entry.id ? null : entry.id)
                        setEditingLimitValue(
                          entry.dailyTokenLimit ? String(entry.dailyTokenLimit) : "",
                        )
                      }}
                      title="Set daily token limit"
                      className="inline-flex items-center justify-center rounded-lg border border-[#E2E8F0] bg-white p-1 text-[#475569] transition-colors hover:border-[#93C5FD] hover:text-[#1D4ED8] disabled:opacity-40"
                    >
                      <SlidersHorizontal className="size-3" />
                    </button>
                    <button
                      type="button"
                      disabled={isRowBusy}
                      onClick={() =>
                        entries.length === 1
                          ? void onRemoveAll(meta.id)
                          : void onRemoveEntry(meta.id, entry.id)
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2 py-1 text-[11px] font-medium text-[#64748B] transition-colors hover:border-red-200 hover:bg-red-50 hover:text-[#DC2626] disabled:opacity-40"
                    >
                      <Trash2 className="size-3" />
                      Remove
                    </button>
                  </div>
                </div>

                {/* Real Token Usage Metrics Row */}
                <div className="mt-2 grid grid-cols-3 gap-2 text-[11px]">
                  <div className="rounded-lg bg-white px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-[#94A3B8]">Today</span>
                    <span className="font-semibold text-[#1E293B]">
                      {formatCompactNumber(entry.todayTokens)} tok
                    </span>
                    <span className="ml-1 text-[10px] text-[#64748B]">
                      · {entry.todayRequests} req
                    </span>
                  </div>
                  <div className="rounded-lg bg-white px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-[#94A3B8]">All-time</span>
                    <span className="font-semibold text-[#1E293B]">
                      {formatCompactNumber(entry.totalTokens)} tok
                    </span>
                    <span className="ml-1 text-[10px] text-[#64748B]">
                      ({formatCompactNumber(entry.promptTokens)} in /{" "}
                      {formatCompactNumber(entry.completionTokens)} out)
                    </span>
                  </div>
                  <div className="rounded-lg bg-white px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-[#94A3B8]">Activity</span>
                    <span className="font-semibold text-[#1E293B]">
                      {formatRelativeTime(entry.lastUsedAt)}
                    </span>
                  </div>
                </div>

                {/* Optional Daily Token Limit Progress Bar */}
                {limitPct !== null && entry.dailyTokenLimit && (
                  <div className="mt-2">
                    <div className="flex items-center justify-between text-[10px] text-[#64748B]">
                      <span>
                        Daily budget: {formatCompactNumber(entry.todayTokens)} /{" "}
                        {formatCompactNumber(entry.dailyTokenLimit)} tokens
                      </span>
                      <span
                        className={limitPct >= 90 ? "font-semibold text-[#DC2626]" : "font-medium"}
                      >
                        {limitPct}%
                      </span>
                    </div>
                    <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-slate-200">
                      <div
                        className={`h-full rounded-full transition-all ${
                          limitPct >= 90
                            ? "bg-[#DC2626]"
                            : limitPct >= 70
                              ? "bg-[#D97706]"
                              : "bg-[#2563EB]"
                        }`}
                        style={{ width: `${limitPct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Inline Daily Limit Editor */}
                {editingLimitId === entry.id && (
                  <div className="mt-2 flex items-center gap-2 rounded-lg border border-blue-200 bg-white p-2">
                    <input
                      type="number"
                      min={0}
                      step={10000}
                      value={editingLimitValue}
                      onChange={(e) => setEditingLimitValue(e.target.value)}
                      placeholder="Daily token limit (blank = none)"
                      aria-label={`Daily token limit for ${entry.label}`}
                      className="h-7 flex-1 rounded-md border border-[#E2E8F0] px-2 text-xs text-[#1E293B] outline-none focus:border-[#2563EB]"
                    />
                    <button
                      type="button"
                      onClick={() => void handleSaveEntryLimit(entry.id)}
                      className="rounded-md bg-[#2563EB] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#1D4ED8]"
                    >
                      Save
                    </button>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      ) : status.set ? (
        <div className="flex items-center justify-between rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2.5">
          <div className="flex items-center gap-2 text-xs text-[#1E293B]">
            <span className="font-semibold">Primary key</span>
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-[#475569] ring-1 ring-slate-200">
              ····{status.hint}
            </code>
          </div>
          <button
            type="button"
            disabled={disabled || busy}
            onClick={() => void onRemoveAll(meta.id)}
            className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] font-medium text-[#64748B] transition-colors hover:border-red-200 hover:bg-red-50 hover:text-[#DC2626] disabled:opacity-40"
          >
            <Trash2 className="size-3" />
            Remove
          </button>
        </div>
      ) : null}

      {/* Add / Replace Key Form */}
      <form onSubmit={handlePrimarySubmit} className="space-y-2.5 border-t border-[#E2E8F0] pt-3">
        <div className="flex items-center justify-between">
          <label htmlFor={`key-${meta.id}`} className="text-xs font-semibold text-[#1E293B]">
            {status.set ? "Replace key" : "API key"}
          </label>
          <button
            type="button"
            onClick={() => setShowOptions((v) => !v)}
            className="text-[11px] font-medium text-[#2563EB] hover:underline"
          >
            {showOptions ? "Hide label & limit" : "+ Label / daily limit"}
          </button>
        </div>

        {showOptions && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="Nickname (e.g. Personal, Backup)"
              maxLength={48}
              disabled={disabled || busy}
              className="h-9 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-3 text-xs text-[#1E293B] outline-none transition focus:border-[#2563EB] focus:bg-white"
            />
            <input
              type="number"
              min={0}
              step={50000}
              value={limitInput}
              onChange={(e) => setLimitInput(e.target.value)}
              placeholder="Daily token limit (optional)"
              disabled={disabled || busy}
              className="h-9 rounded-lg border border-[#E2E8F0] bg-[#F7F9FC] px-3 text-xs text-[#1E293B] outline-none transition focus:border-[#2563EB] focus:bg-white"
            />
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <input
            id={`key-${meta.id}`}
            type="password"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
            placeholder={meta.placeholder}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            spellCheck={false}
            disabled={disabled || busy}
            className="h-9 min-w-[180px] flex-1 rounded-xl border border-[#E2E8F0] bg-[#F7F9FC] px-3 font-mono text-xs text-[#1E293B] outline-none transition placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white focus:ring-2 focus:ring-blue-500/15 disabled:opacity-50"
          />

          {status.set ? (
            <>
              <button
                type="button"
                disabled={!canSubmit}
                onClick={() => void handleAddAnother()}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-[#2563EB] px-3.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-[#1D4ED8] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                Add key
              </button>
              <button
                type="submit"
                disabled={!canSubmit}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-[#E2E8F0] bg-white px-3 text-xs font-semibold text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <KeyRound className="size-3.5" />
                Update key
              </button>
            </>
          ) : (
            <button
              type="submit"
              disabled={!canSubmit}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-[#2563EB] px-4 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-[#1D4ED8] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busy ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <KeyRound className="size-3.5" />
              )}
              Save key
            </button>
          )}
        </div>

        {feedback && (
          <div
            role={feedback.kind === "error" ? "alert" : "status"}
            className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs ${
              feedback.kind === "success"
                ? "border-emerald-200 bg-emerald-50 text-[#059669]"
                : feedback.kind === "warning"
                  ? "border-amber-200 bg-amber-50 text-[#D97706]"
                  : "border-red-200 bg-red-50 text-[#DC2626]"
            }`}
          >
            {feedback.kind === "success" ? (
              <CheckCircle2 className="size-3.5 shrink-0" />
            ) : (
              <AlertCircle className="size-3.5 shrink-0" />
            )}
            <span>{feedback.text}</span>
          </div>
        )}
      </form>
    </section>
  )
}

export default function ApiKeysSettingsPage() {
  const { data: session, status } = useSession()
  const router = useRouter()

  const isGuest = session?.user?.role === "guest"
  const signedIn = status === "authenticated" && !isGuest
  const {
    data,
    isLoading,
    error,
    busyProvider,
    busyKeyId,
    refresh,
    saveKey,
    addKey,
    updateKeyEntry,
    removeKeyEntry,
    removeKey,
  } = useLlmKeys(signedIn)

  const [feedback, setFeedback] = useState<
    Partial<Record<LlmProvider, { kind: "success" | "warning" | "error"; text: string }>>
  >({})

  useEffect(() => {
    if (status === "unauthenticated" || isGuest) {
      router.push("/login")
    }
  }, [status, isGuest, router])

  const role = (session?.user?.role as string) || ""
  const hasCalendarSettings =
    role === "student" || role.startsWith("faculty") || role.startsWith("dean") || role === "registrar"

  const entriesByProvider = useMemo(() => {
    const map: Record<LlmProvider, LlmKeyEntry[]> = { groq: [], gemini: [] }
    for (const entry of data?.entries ?? []) {
      if (entry.provider === "groq" || entry.provider === "gemini") {
        map[entry.provider].push(entry)
      }
    }
    return map
  }, [data?.entries])

  if (status === "loading" || status === "unauthenticated" || isGuest) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-[#F7F9FC]">
        <Loader2 className="size-7 animate-spin text-[#2563EB]" />
      </div>
    )
  }

  const handleSavePrimary = async (
    provider: LlmProvider,
    apiKey: string,
    label?: string,
    dailyTokenLimit?: number,
  ): Promise<boolean> => {
    setFeedback((prev) => ({ ...prev, [provider]: undefined }))
    const outcome = await saveKey(provider, apiKey, label, dailyTokenLimit)
    if (!outcome.ok) {
      setFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: outcome.error } }))
      return false
    }
    setFeedback((prev) => ({
      ...prev,
      [provider]: outcome.verified
        ? { kind: "success", text: "Key saved. AURA will use it for your questions." }
        : {
            kind: "warning",
            text: "Key saved, but the provider could not be reached to check it right now.",
          },
    }))
    return true
  }

  const handleAddEntry = async (
    provider: LlmProvider,
    apiKey: string,
    options?: { label?: string; dailyTokenLimit?: number },
  ): Promise<boolean> => {
    setFeedback((prev) => ({ ...prev, [provider]: undefined }))
    const outcome = await addKey(provider, apiKey, options)
    if (!outcome.ok) {
      setFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: outcome.error } }))
      return false
    }
    setFeedback((prev) => ({
      ...prev,
      [provider]: outcome.verified
        ? { kind: "success", text: "Key added to your failover pool." }
        : {
            kind: "warning",
            text: "Key added, but the provider could not be reached to check it right now.",
          },
    }))
    return true
  }

  const handleUpdateEntry = async (
    provider: LlmProvider,
    keyId: string,
    patch: {
      label?: string
      isActive?: boolean
      isPrimary?: boolean
      dailyTokenLimit?: number
      clearDailyLimit?: boolean
    },
  ) => {
    const outcome = await updateKeyEntry(provider, keyId, patch)
    if (!outcome.ok) {
      setFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: outcome.error } }))
    }
  }

  const handleRemoveEntry = async (provider: LlmProvider, keyId: string) => {
    const outcome = await removeKeyEntry(provider, keyId)
    if (!outcome.ok) {
      setFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: outcome.error } }))
      return
    }
    setFeedback((prev) => ({ ...prev, [provider]: { kind: "success", text: "Key removed." } }))
  }

  const handleRemoveAll = async (provider: LlmProvider) => {
    const outcome = await removeKey(provider)
    if (!outcome.ok) {
      setFeedback((prev) => ({ ...prev, [provider]: { kind: "error", text: outcome.error } }))
      return
    }
    setFeedback((prev) => ({ ...prev, [provider]: { kind: "success", text: "Key removed." } }))
  }

  const usage = data?.usage
  const todayTokens = usage?.todayTokens ?? 0
  const todayRequests = usage?.todayRequests ?? 0
  const totalTokens = usage?.totalTokens ?? 0
  const promptTokens = usage?.promptTokens ?? 0
  const completionTokens = usage?.completionTokens ?? 0
  const activeKeyCount =
    usage?.activeKeyCount ??
    ((data?.keys.groq.set ? 1 : 0) + (data?.keys.gemini.set ? 1 : 0))
  const groqActive =
    usage?.byProvider.groq.activeKeyCount ?? (data?.keys.groq.set ? 1 : 0)
  const geminiActive =
    usage?.byProvider.gemini.activeKeyCount ?? (data?.keys.gemini.set ? 1 : 0)

  return (
    <WorkspaceShell
      section="settings"
      activeHref="/settings/api-keys"
      title="API Keys & Token Usage"
      subtitle="Add multiple Groq and Gemini keys with automatic failover, daily token budgets, and live usage tracking."
      badge="BYOK Pool"
      showCalendarSettings={hasCalendarSettings}
      contentClassName="max-w-6xl space-y-4"
      headerActions={
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={isLoading}
          className="inline-flex items-center gap-1.5 rounded-xl border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-semibold text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#EFF6FF] hover:text-[#1D4ED8] disabled:opacity-50"
        >
          <RefreshCw className={`size-3.5 text-[#2563EB] ${isLoading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      }
    >
      {isLoading && !data ? (
        <SurfaceCard padding="lg" className="flex items-center justify-center py-12">
          <Loader2 className="size-5 animate-spin text-[#2563EB]" />
          <span className="ml-2.5 text-sm text-[#64748B]">Loading your API keys and usage…</span>
        </SurfaceCard>
      ) : error ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-red-200 bg-red-50 px-5 py-4 text-sm text-[#DC2626]"
        >
          <div className="flex items-center gap-2.5">
            <AlertCircle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void refresh()}
            className="rounded-lg border border-red-200 bg-white px-3 py-1.5 text-xs font-semibold text-[#DC2626] hover:bg-red-50"
          >
            Retry
          </button>
        </div>
      ) : data ? (
        <>
          {!data.storageReady && (
            <div
              role="status"
              className="flex items-center gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-[#B45309]"
            >
              <AlertCircle className="size-4 shrink-0 text-[#D97706]" />
              Saving personal API keys is not enabled on this server yet.
            </div>
          )}

          {/* Top 4-Card Live Telemetry & Quota Ribbon */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {data.quota ? (
              <QuotaTile quota={data.quota} />
            ) : (
              <SurfaceCard padding="sm" className="flex flex-col justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#64748B]">
                  Daily Question Quota
                </span>
                <p className="mt-2 text-sm font-semibold text-[#172554]">Unavailable</p>
                <p className="mt-1 text-[11px] text-[#64748B]">
                  Quota metrics will appear once chat service responds.
                </p>
              </SurfaceCard>
            )}

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#64748B]">
                  Tokens Today
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-[#EFF6FF] text-[#2563EB]">
                  <Activity className="size-3.5" />
                </span>
              </div>
              <p className="mt-1.5 text-xl font-bold tracking-tight text-[#172554]">
                {formatCompactNumber(todayTokens)}
              </p>
              <p className="mt-1 text-[11px] text-[#64748B]">
                {todayRequests} {todayRequests === 1 ? "request" : "requests"} today · Resets UTC midnight
              </p>
            </SurfaceCard>

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#64748B]">
                  All-Time Token Usage
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                  <Sparkles className="size-3.5" />
                </span>
              </div>
              <p className="mt-1.5 text-xl font-bold tracking-tight text-[#172554]">
                {formatCompactNumber(totalTokens)}
              </p>
              <p className="mt-1 text-[11px] text-[#64748B]">
                {formatCompactNumber(promptTokens)} input · {formatCompactNumber(completionTokens)} output
              </p>
            </SurfaceCard>

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-[#64748B]">
                  Active Key Pool
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-emerald-50 text-[#059669]">
                  <Layers className="size-3.5" />
                </span>
              </div>
              <div className="mt-1.5 flex items-baseline gap-2">
                <p className="text-xl font-bold tracking-tight text-[#172554]">
                  {activeKeyCount}
                </p>
                <span className="text-xs font-medium text-[#64748B]">
                  ({groqActive} Groq · {geminiActive} Gemini)
                </span>
              </div>
              <p className="mt-1 text-[11px] text-[#64748B]">
                {activeKeyCount >= 2
                  ? "Automatic failover enabled across active keys."
                  : "Add backup keys to avoid rate-limit interruptions."}
              </p>
            </SurfaceCard>
          </div>

          {/* 2-Column Side-by-Side Provider Workspace */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {PROVIDERS.map((meta) => (
              <ProviderPanel
                key={meta.id}
                meta={meta}
                status={data.keys[meta.id]}
                entries={entriesByProvider[meta.id]}
                disabled={!data.storageReady}
                busy={busyProvider === meta.id}
                busyKeyId={busyKeyId}
                onSavePrimary={handleSavePrimary}
                onAddEntry={handleAddEntry}
                onUpdateEntry={handleUpdateEntry}
                onRemoveEntry={handleRemoveEntry}
                onRemoveAll={handleRemoveAll}
                feedback={feedback[meta.id] ?? null}
              />
            ))}
          </div>

          {/* Compact Security Footer */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E2E8F0] bg-white/80 px-4 py-2.5 text-[11px] text-[#64748B]">
            <div className="flex items-center gap-2">
              <ShieldCheck className="size-3.5 shrink-0 text-[#2563EB]" />
              <span>
                Keys are Fernet-encrypted at rest and never shown again (only the last 4 characters).
                Your keys count against your own provider account and can be paused or removed anytime.
              </span>
            </div>
            <div className="flex items-center gap-3 font-medium text-[#2563EB]">
              <a
                href="https://ai.google.dev/gemini-api/terms"
                target="_blank"
                rel="noopener noreferrer"
                className="hover:underline"
              >
                Gemini API terms
              </a>
              <a
                href="https://console.groq.com/docs/your-data"
                target="_blank"
                rel="noopener noreferrer"
                className="hover:underline"
              >
                Groq data policy
              </a>
            </div>
          </div>
        </>
      ) : null}
    </WorkspaceShell>
  )
}
