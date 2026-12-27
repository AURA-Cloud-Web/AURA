"use client"

import { useMemo, useState } from "react"
import {
  AlertCircle,
  CheckCircle2,
  Cpu,
  ExternalLink,
  KeyRound,
  Loader2,
  Pause,
  Play,
  Plus,
  SlidersHorizontal,
  Star,
  Trash2,
} from "lucide-react"

import type { LlmKeyEntry, LlmKeyStatus, LlmProvider } from "@/lib/llm-keys-types"
import { StatusPill } from "@/components/ui/aura-primitives"
import { FieldError } from "@/components/ui/field-error"
import { toastError } from "@/lib/toast"

export interface LlmProviderMeta {
  id: LlmProvider
  name: string
  tagline: string
  /** Shown under the form: what makes a second key worth adding. */
  poolNote?: string
  placeholder: string
  getKeyUrl: string
  getKeyLabel: string
  accentBg: string
  accentText: string
  accentBorder: string
}

export const LLM_PROVIDER_META: LlmProviderMeta[] = [
  {
    id: "groq",
    name: "Groq",
    tagline: "Recommended first · When one key hits its limit, AURA moves to the next.",
    poolNote:
      "Groq limits apply to the whole account, so a second key from the same Groq account shares the first one's limit.",
    placeholder: "gsk_…",
    getKeyUrl: "https://console.groq.com/keys",
    getKeyLabel: "Get a Groq key",
    accentBg: "bg-accent",
    accentText: "text-aura-cobalt-hover",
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

export function formatCompactNumber(value: number): string {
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

interface ProviderPanelProps {
  meta: LlmProviderMeta
  /** Scopes the form's element ids when the panel is not on the user's own settings page. */
  idPrefix?: string
  status: LlmKeyStatus
  entries: LlmKeyEntry[]
  disabled: boolean
  busy: boolean
  busyKeyId: string | null
  /** Saves the first key, or overwrites the primary one. Omit to only ever add keys. */
  onSavePrimary?: (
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

export function LlmProviderPanel({
  meta,
  idPrefix = "key",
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

  const [checkKey, setCheckKey] = useState(false)

  const trimmed = apiKey.trim()
  const keyTooShort = checkKey && trimmed.length > 0 && trimmed.length < 16
  const canSubmit = !disabled && !busy && trimmed.length >= 16
  const hasEntries = entries.length > 0
  const activeCount = entries.filter((e) => e.isActive).length

  const parsedLimit = useMemo(() => {
    const num = Number(limitInput.replace(/,/g, "").trim())
    return Number.isFinite(num) && num > 0 ? Math.floor(num) : undefined
  }, [limitInput])

  const handleSavePrimary = async () => {
    if (!canSubmit || !onSavePrimary) return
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

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    // Enter must never overwrite a saved key: that takes the explicit button.
    void (status.set || !onSavePrimary ? handleAddAnother() : handleSavePrimary())
  }

  const handleSaveEntryLimit = async (entryId: string) => {
    const clean = editingLimitValue.replace(/,/g, "").trim()
    if (!clean) {
      await onUpdateEntry(meta.id, entryId, { clearDailyLimit: true })
    } else {
      const val = Number(clean)
      if (!Number.isFinite(val) || val < 1) {
        toastError("The daily limit must be a number above 0. Leave it empty for no limit.")
        return
      }
      await onUpdateEntry(meta.id, entryId, { dailyTokenLimit: Math.floor(val) })
    }
    setEditingLimitId(null)
    setEditingLimitValue("")
  }

  return (
    <section className="flex flex-col justify-between gap-3.5 rounded-2xl border border-border bg-card p-5 shadow-[0_1px_3px_rgba(23,37,84,0.04),0_8px_24px_-16px_rgba(23,37,84,0.08)]">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex size-7 items-center justify-center rounded-lg border ${meta.accentBg} ${meta.accentText} ${meta.accentBorder}`}
            >
              <Cpu className="size-3.5" />
            </span>
            <h2 className="text-sm font-bold text-aura-navy">{meta.name}</h2>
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
          <p className="mt-1 text-xs leading-relaxed text-quiet">{meta.tagline}</p>
        </div>
        <a
          href={meta.getKeyUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border bg-aura-surface-subtle px-2.5 py-1.5 text-[11px] font-semibold text-aura-cobalt transition-colors hover:border-hover-line hover:bg-accent"
        >
          {meta.getKeyLabel}
          <ExternalLink className="size-3" />
        </a>
      </div>

      {/* Saved Keys & Per-Key Token Usage List */}
      {hasEntries ? (
        <div className="max-h-[440px] space-y-2 overflow-y-auto pr-0.5">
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
                    ? "border-border bg-aura-surface-subtle"
                    : "border-slate-200/80 bg-slate-50/70 opacity-75"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate text-xs font-semibold text-aura-navy">
                      {entry.label || "Primary key"}
                    </span>
                    <code className="rounded bg-card px-1.5 py-0.5 font-mono text-[11px] text-aura-slate ring-1 ring-slate-200/80">
                      ····{entry.hint}
                    </code>
                    {entry.isPrimary && entry.isActive && (
                      <span className="rounded-full bg-accent px-1.5 py-0.5 text-[10px] font-semibold text-aura-cobalt-hover">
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
                        className="rounded-full bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-600 ring-1 ring-amber-200/80"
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
                        className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2 py-1 text-[11px] font-medium text-aura-slate transition-colors hover:border-hover-line hover:text-aura-cobalt-hover disabled:opacity-40"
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
                        className="inline-flex items-center justify-center rounded-lg border border-border bg-card p-1 text-aura-slate transition-colors hover:border-hover-line hover:text-aura-cobalt-hover disabled:opacity-40"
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
                      className="inline-flex items-center justify-center rounded-lg border border-border bg-card p-1 text-aura-slate transition-colors hover:border-hover-line hover:text-aura-cobalt-hover disabled:opacity-40"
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
                      className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2 py-1 text-[11px] font-medium text-quiet transition-colors hover:border-red-200 hover:bg-red-50 hover:text-destructive disabled:opacity-40"
                    >
                      <Trash2 className="size-3" />
                      Remove
                    </button>
                  </div>
                </div>

                {/* Real Token Usage Metrics Row */}
                <div className="mt-2 grid grid-cols-3 gap-2 text-[11px]">
                  <div className="rounded-lg bg-card px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-quiet">Today</span>
                    <span className="font-semibold text-aura-navy-soft">
                      {formatCompactNumber(entry.todayTokens)} tok
                    </span>
                    <span className="ml-1 text-[10px] text-quiet">
                      · {entry.todayRequests} req
                    </span>
                  </div>
                  <div className="rounded-lg bg-card px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-quiet">All-time</span>
                    <span className="font-semibold text-aura-navy-soft">
                      {formatCompactNumber(entry.totalTokens)} tok
                    </span>
                    <span className="ml-1 text-[10px] text-quiet">
                      ({formatCompactNumber(entry.promptTokens)} in /{" "}
                      {formatCompactNumber(entry.completionTokens)} out)
                    </span>
                  </div>
                  <div className="rounded-lg bg-card px-2 py-1 ring-1 ring-slate-200/70">
                    <span className="block text-[10px] text-quiet">Activity</span>
                    <span className="font-semibold text-aura-navy-soft">
                      {formatRelativeTime(entry.lastUsedAt)}
                    </span>
                  </div>
                </div>

                {/* Optional Daily Token Limit Progress Bar */}
                {limitPct !== null && entry.dailyTokenLimit && (
                  <div className="mt-2">
                    <div className="flex items-center justify-between text-[10px] text-quiet">
                      <span>
                        Daily budget: {formatCompactNumber(entry.todayTokens)} /{" "}
                        {formatCompactNumber(entry.dailyTokenLimit)} tokens
                      </span>
                      <span
                        className={limitPct >= 90 ? "font-semibold text-destructive" : "font-medium"}
                      >
                        {limitPct}%
                      </span>
                    </div>
                    <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-slate-200">
                      <div
                        className={`h-full rounded-full transition-all ${
                          limitPct >= 90
                            ? "bg-red-600"
                            : limitPct >= 70
                              ? "bg-amber-600"
                              : "bg-primary"
                        }`}
                        style={{ width: `${limitPct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Inline Daily Limit Editor */}
                {editingLimitId === entry.id && (
                  <div className="mt-2 flex items-center gap-2 rounded-lg border border-blue-200 bg-card p-2">
                    <input
                      type="number"
                      min={0}
                      step={10000}
                      value={editingLimitValue}
                      onChange={(e) => setEditingLimitValue(e.target.value)}
                      placeholder="Daily token limit (blank = none)"
                      aria-label={`Daily token limit for ${entry.label}`}
                      className="h-7 flex-1 rounded-md border border-border px-2 text-xs text-aura-navy-soft outline-none focus:border-aura-cobalt"
                    />
                    <button
                      type="button"
                      onClick={() => void handleSaveEntryLimit(entry.id)}
                      className="rounded-md bg-primary px-2.5 py-1 text-[11px] font-semibold text-primary-foreground hover:bg-action-hover"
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
        <div className="flex items-center justify-between rounded-xl border border-border bg-aura-surface-subtle px-3 py-2.5">
          <div className="flex items-center gap-2 text-xs text-aura-navy-soft">
            <span className="font-semibold">Primary key</span>
            <code className="rounded bg-card px-1.5 py-0.5 font-mono text-[11px] text-aura-slate ring-1 ring-slate-200">
              ····{status.hint}
            </code>
          </div>
          <button
            type="button"
            disabled={disabled || busy}
            onClick={() => void onRemoveAll(meta.id)}
            className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2.5 py-1 text-[11px] font-medium text-quiet transition-colors hover:border-red-200 hover:bg-red-50 hover:text-destructive disabled:opacity-40"
          >
            <Trash2 className="size-3" />
            Remove
          </button>
        </div>
      ) : null}

      {/* Add / Replace Key Form */}
      <form onSubmit={handleSubmit} className="space-y-2.5 border-t border-border pt-3">
        <div className="flex items-center justify-between">
          <label htmlFor={`${idPrefix}-${meta.id}`} className="text-xs font-semibold text-aura-navy-soft">
            {status.set ? "Add another key" : "API key"}
          </label>
          <button
            type="button"
            onClick={() => setShowOptions((v) => !v)}
            className="text-[11px] font-medium text-aura-cobalt hover:underline"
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
              className="h-9 rounded-lg border border-border bg-aura-surface-subtle px-3 text-xs text-aura-navy-soft outline-none transition focus:border-aura-cobalt focus:bg-card"
            />
            <input
              type="number"
              min={0}
              step={50000}
              value={limitInput}
              onChange={(e) => setLimitInput(e.target.value)}
              placeholder="Daily token limit (optional)"
              disabled={disabled || busy}
              className="h-9 rounded-lg border border-border bg-aura-surface-subtle px-3 text-xs text-aura-navy-soft outline-none transition focus:border-aura-cobalt focus:bg-card"
            />
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <input
            id={`${idPrefix}-${meta.id}`}
            type="password"
            value={apiKey}
            onChange={(e) => {
              setApiKey(e.target.value)
              setCheckKey(false)
            }}
            onBlur={() => setCheckKey(true)}
            aria-invalid={keyTooShort || undefined}
            aria-describedby={keyTooShort ? `${idPrefix}-${meta.id}-error` : undefined}
            placeholder={meta.placeholder}
            autoComplete="off"
            autoCorrect="off"
            autoCapitalize="off"
            spellCheck={false}
            disabled={disabled || busy}
            className="h-9 min-w-[180px] flex-1 rounded-xl border border-border bg-aura-surface-subtle px-3 font-mono text-xs text-aura-navy-soft outline-none transition placeholder:text-quiet focus:border-aura-cobalt focus:bg-card focus:ring-2 focus:ring-blue-500/15 disabled:opacity-50"
          />

          {status.set ? (
            <>
              <button
                type="submit"
                disabled={!canSubmit}
                className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-primary-foreground shadow-sm transition-colors hover:bg-action-hover disabled:cursor-not-allowed disabled:opacity-40"
              >
                {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Plus className="size-3.5" />}
                Add key
              </button>
              {onSavePrimary && (
                <button
                  type="button"
                  disabled={!canSubmit}
                  onClick={() => void handleSavePrimary()}
                  title="Overwrites the key used first"
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-border bg-card px-3 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <KeyRound className="size-3.5" />
                  Replace primary
                </button>
              )}
            </>
          ) : (
            <button
              type="submit"
              disabled={!canSubmit}
              className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-semibold text-primary-foreground shadow-sm transition-colors hover:bg-action-hover disabled:cursor-not-allowed disabled:opacity-40"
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

        <FieldError
          id={`${idPrefix}-${meta.id}-error`}
          message={keyTooShort ? "That looks too short for a key. Check that you copied all of it." : undefined}
        />

        {meta.poolNote && <p className="text-[11px] leading-snug text-quiet">{meta.poolNote}</p>}

        {feedback && (
          <div
            role={feedback.kind === "error" ? "alert" : "status"}
            className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs ${
              feedback.kind === "success"
                ? "border-emerald-200 bg-emerald-50 text-emerald-600"
                : feedback.kind === "warning"
                  ? "border-amber-200 bg-amber-50 text-amber-600"
                  : "border-red-200 bg-red-50 text-destructive"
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
