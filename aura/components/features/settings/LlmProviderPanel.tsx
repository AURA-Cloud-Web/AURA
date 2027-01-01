"use client"

import { useMemo, useState } from "react"
import { AlertCircle, CheckCircle2, ExternalLink, Loader2, Pause, Play, Plus, SlidersHorizontal, Star, Trash2 } from "lucide-react"

import type { LlmKeyEntry, LlmKeyStatus, LlmProvider } from "@/lib/llm-keys-types"
import { StatusPill } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field-error"
import { inputClass } from "@/components/ui/fields"
import { toastError } from "@/lib/toast"

export interface LlmProviderMeta {
  id: LlmProvider
  name: string
  tagline: string
  /** Shown under the form once there is a key: what makes a second one worth adding. */
  poolNote?: string
  placeholder: string
  getKeyUrl: string
  getKeyLabel: string
}

export const LLM_PROVIDER_META: LlmProviderMeta[] = [
  {
    id: "groq",
    name: "Groq",
    tagline: "You can start with Groq’s free plan.",
    poolNote:
      "Groq limits apply to the whole account, so a second key from the same Groq account shares the first one's limit.",
    placeholder: "gsk_…",
    getKeyUrl: "https://console.groq.com/keys",
    getKeyLabel: "Get a Groq key",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    tagline: "Works alone or with Groq. When you have both, Gemini writes the final answer.",
    poolNote:
      "Google limits apply to the whole project, so a second key from the same Google project shares the first one's limit.",
    placeholder: "AIza…",
    getKeyUrl: "https://aistudio.google.com/apikey",
    getKeyLabel: "Get a Gemini key",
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
  if (Number.isNaN(ts)) return "Used recently"
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000))
  if (diffSec < 60) return "Used just now"
  if (diffSec < 3600) return `Used ${Math.floor(diffSec / 60)} min ago`
  if (diffSec < 86400) return `Used ${Math.floor(diffSec / 3600)} h ago`
  return `Used ${Math.floor(diffSec / 86400)} d ago`
}

function KeyGuide({ meta, hasKey }: { meta: LlmProviderMeta; hasKey: boolean }) {
  const gemini = meta.id === "gemini"
  return (
    <details className="rounded-xl bg-aura-surface-subtle px-3.5 text-sm text-aura-slate">
      <summary className="cursor-pointer py-3 font-semibold text-aura-cobalt-hover">
        How to get a free {gemini ? "Gemini" : "Groq"} API key
      </summary>
      <ol className="list-decimal space-y-2 pl-5 leading-relaxed marker:font-semibold">
        <li>
          Open{" "}
          <a href={meta.getKeyUrl} target="_blank" rel="noopener noreferrer"
            className="font-medium text-aura-cobalt underline underline-offset-2">
            {gemini ? "Google AI Studio" : "Groq Console"}
          </a>{" "}
          and sign in. {gemini ? "Review the terms if prompted." : "Create an account if needed."}
        </li>
        {gemini ? (
          <>
            <li>Look for a default key on a free-tier project. If you have one, skip to step 4.</li>
            <li>Choose <strong>Create API key</strong> and name it AURA. Select or create a free-tier project and confirm.
              To use an existing project, import it under Dashboard → Projects. Complete any required verification.</li>
            <li>Copy the key. A new key can take a minute to work.</li>
          </>
        ) : (
          <>
            <li>Check that your organization is on the Free plan. Open <strong>API Keys</strong> and choose <strong>Create API Key</strong>.</li>
            <li>Name the key AURA and confirm. Copy the key before closing the window.</li>
          </>
        )}
        <li>Return here, paste the key in the {meta.name} field below and select <strong>{hasKey ? "Add key" : "Save key"}</strong>.</li>
      </ol>
      <p className="mt-3 border-t border-border py-3 text-xs leading-relaxed">
        Free tiers have usage limits. Avoid enabling billing to stay on the free tier. Keep your key private and never paste it in chat.
      </p>
    </details>
  )
}

interface ProviderPanelProps {
  showGuide?: boolean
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
  showGuide = false,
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
    <section className="flex flex-col gap-4 rounded-2xl border border-border bg-card p-4 sm:p-5">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="text-base font-semibold tracking-tight text-foreground">{meta.name}</h2>
            <StatusPill tone={status.set ? "success" : "neutral"}>
              {!status.set ? "No key yet"
                : entries.length > 1 ? `${activeCount} of ${entries.length} keys in use`
                : `Key ending ${status.hint}`}
            </StatusPill>
          </div>
          <a
            href={meta.getKeyUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-9 items-center gap-1.5 text-sm font-medium text-aura-cobalt underline-offset-2 hover:underline"
          >
            {meta.getKeyLabel}
            <ExternalLink className="size-3.5" aria-hidden="true" />
          </a>
        </div>
        <p className="mt-1 text-pretty text-sm text-aura-slate">{meta.tagline}</p>
      </div>
      {showGuide && !disabled ? <KeyGuide meta={meta} hasKey={status.set} /> : null}

      {hasEntries ? (
        <div className="divide-y divide-border border-y border-border">
          {entries.map((entry) => {
            const isRowBusy = busyKeyId === entry.id || busy
            const limitPct =
              entry.dailyTokenLimit && entry.dailyTokenLimit > 0
                ? Math.min(100, Math.round((entry.todayTokens / entry.dailyTokenLimit) * 100))
                : null

            return (
              <div
                key={entry.id}
                className="py-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="truncate text-sm font-semibold text-foreground">{entry.label || "Primary key"}</span>
                    <code className="font-mono text-xs text-quiet">····{entry.hint}</code>
                    {entry.isPrimary && entry.isActive ? <StatusPill tone="blue">Used first</StatusPill> : null}
                    {!entry.isActive ? <StatusPill>Paused</StatusPill> : null}
                    {entry.lastError ? <StatusPill tone="warning" className="whitespace-normal">{entry.lastError}</StatusPill> : null}
                  </div>

                  <div className="-mr-2 flex items-center">
                    {!entry.isPrimary && entries.length > 1 ? (
                      <Button variant="ghost" size="icon" disabled={isRowBusy} title="Set as primary key" aria-label={`Use ${entry.label || "this key"} first`}
                        onClick={() => void onUpdateEntry(meta.id, entry.id, { isPrimary: true })}>
                        <Star aria-hidden="true" />
                      </Button>
                    ) : null}
                    {entries.length > 1 ? (
                      <Button variant="ghost" size="icon" disabled={isRowBusy} title={entry.isActive ? "Pause key" : "Resume key"}
                        onClick={() => void onUpdateEntry(meta.id, entry.id, { isActive: !entry.isActive })}>
                        {entry.isActive ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
                      </Button>
                    ) : null}
                    <Button variant="ghost" size="icon" disabled={isRowBusy} title="Set daily token limit"
                      onClick={() => {
                        setEditingLimitId(editingLimitId === entry.id ? null : entry.id)
                        setEditingLimitValue(entry.dailyTokenLimit ? String(entry.dailyTokenLimit) : "")
                      }}>
                      <SlidersHorizontal aria-hidden="true" />
                    </Button>
                    <Button variant="ghost" size="icon" disabled={isRowBusy} title="Remove" className="hover:text-destructive"
                      onClick={() => entries.length === 1 ? void onRemoveAll(meta.id) : void onRemoveEntry(meta.id, entry.id)}>
                      <Trash2 aria-hidden="true" />
                    </Button>
                  </div>
                </div>

                <p className="mt-0.5 text-sm text-aura-slate">
                  {formatCompactNumber(entry.todayTokens)} tokens today in {entry.todayRequests} {entry.todayRequests === 1 ? "request" : "requests"},{" "}
                  {formatCompactNumber(entry.totalTokens)} in total. {formatRelativeTime(entry.lastUsedAt)}.
                </p>

                {limitPct !== null && entry.dailyTokenLimit ? (
                  <div className="mt-2">
                    <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                      <div
                        className={`h-full rounded-full transition-all ${limitPct >= 90 ? "bg-red-600" : limitPct >= 70 ? "bg-amber-600" : "bg-primary"}`}
                        style={{ width: `${limitPct}%` }}
                      />
                    </div>
                    <p className={`mt-1 text-xs ${limitPct >= 90 ? "font-medium text-destructive" : "text-quiet"}`}>
                      {limitPct}% of your {formatCompactNumber(entry.dailyTokenLimit)} token limit used today
                    </p>
                  </div>
                ) : null}

                {editingLimitId === entry.id ? (
                  <div className="mt-3 flex items-center gap-2">
                    <input
                      type="number"
                      min={0}
                      step={10000}
                      value={editingLimitValue}
                      onChange={(e) => setEditingLimitValue(e.target.value)}
                      placeholder="Tokens a day, empty for no limit"
                      aria-label={`Daily token limit for ${entry.label}`}
                      className={inputClass}
                    />
                    <Button onClick={() => void handleSaveEntryLimit(entry.id)}>Save</Button>
                  </div>
                ) : null}
              </div>
            )
          })}
        </div>
      ) : status.set ? (
        <div className="flex items-center justify-between gap-2 border-y border-border py-2">
          <p className="text-sm font-semibold text-foreground">
            Primary key <code className="ml-1 font-mono text-xs font-normal text-quiet">····{status.hint}</code>
          </p>
          <Button variant="destructive" size="sm" disabled={disabled || busy} onClick={() => void onRemoveAll(meta.id)}>Remove</Button>
        </div>
      ) : null}

      <form onSubmit={handleSubmit} className="space-y-2.5">
        <div className="flex items-center justify-between">
          <label htmlFor={`${idPrefix}-${meta.id}`} className="text-sm font-medium text-foreground">
            {status.set ? "Add another key" : "API key"}
          </label>
          <Button variant="ghost" size="sm" aria-expanded={showOptions} onClick={() => setShowOptions((v) => !v)} className="-mr-3">
            {showOptions ? "Hide options" : "Name and limit"}
          </Button>
        </div>

        {showOptions && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="Name, such as Backup"
              aria-label="Key name"
              maxLength={48}
              disabled={disabled || busy}
              className={inputClass}
            />
            <input
              type="number"
              min={0}
              step={50000}
              value={limitInput}
              onChange={(e) => setLimitInput(e.target.value)}
              placeholder="Tokens a day (optional)"
              aria-label="Daily token limit"
              disabled={disabled || busy}
              className={inputClass}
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
            className={`${inputClass} min-w-40 flex-1 font-mono`}
          />

          <Button type="submit" disabled={!canSubmit}>
            {busy ? <Loader2 className="animate-spin" /> : status.set ? <Plus aria-hidden="true" /> : null}
            {status.set ? "Add key" : "Save key"}
          </Button>
          {status.set && onSavePrimary ? (
            <Button variant="outline" disabled={!canSubmit} onClick={() => void handleSavePrimary()} title="Overwrites the key used first">
              Replace primary
            </Button>
          ) : null}
        </div>

        <FieldError
          id={`${idPrefix}-${meta.id}-error`}
          message={keyTooShort ? "That looks too short for a key. Check that you copied all of it." : undefined}
        />

        <p className="text-pretty text-xs text-quiet">
          {status.set && meta.poolNote ? meta.poolNote
            : "You can add more keys after this one. When one reaches its limit, AURA uses the next."}
        </p>

        {feedback && (
          <div
            role={feedback.kind === "error" ? "alert" : "status"}
            className={`flex items-start gap-2 rounded-lg px-3 py-2 text-sm ${
              feedback.kind === "success"
                ? "bg-emerald-50 text-emerald-700"
                : feedback.kind === "warning"
                  ? "bg-amber-50 text-amber-800"
                  : "bg-red-50 text-destructive"
            }`}
          >
            {feedback.kind === "success" ? (
              <CheckCircle2 className="mt-0.5 size-4 shrink-0" />
            ) : (
              <AlertCircle className="mt-0.5 size-4 shrink-0" />
            )}
            <span>{feedback.text}</span>
          </div>
        )}
      </form>
    </section>
  )
}
