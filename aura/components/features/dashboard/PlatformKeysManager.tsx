"use client"

import { useState } from "react"
import { AlertCircle, Loader2, RefreshCw } from "lucide-react"

import {
  LLM_PROVIDER_META,
  LlmProviderPanel,
  formatCompactNumber,
  type LlmProviderMeta,
} from "@/components/features/settings/LlmProviderPanel"
import { SurfaceCard } from "@/components/ui/aura-primitives"
import { PLATFORM_KEYS_API, useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmProvider } from "@/lib/llm-keys-types"

type Feedback = { kind: "success" | "warning" | "error"; text: string }

const GROQ: LlmProviderMeta = {
  ...LLM_PROVIDER_META.find((meta) => meta.id === "groq")!,
  name: "Shared Groq keys",
  tagline: "Used for guests and anyone signed in without their own key. Keys are tried from top to bottom.",
}

function Stat({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <SurfaceCard padding="sm">
      <p className="text-xs font-semibold text-quiet">{label}</p>
      <p className="mt-1 text-xl font-bold tracking-tight text-aura-navy">{value}</p>
      <p className="mt-1 text-[11px] leading-snug text-quiet">{detail}</p>
    </SurfaceCard>
  )
}

/** Admin view of the Groq keys shared by everyone who has not saved their own. */
export function PlatformKeysManager() {
  const { data, isLoading, error, busyProvider, busyKeyId, refresh, addKey, updateKeyEntry, removeKeyEntry } =
    useLlmKeys(true, PLATFORM_KEYS_API)
  const [feedback, setFeedback] = useState<Feedback | null>(null)

  if (isLoading && !data) {
    return (
      <SurfaceCard padding="lg" className="flex items-center justify-center py-12">
        <Loader2 className="size-5 animate-spin text-aura-cobalt" />
        <span className="ml-2.5 text-sm text-quiet">Loading shared keys…</span>
      </SurfaceCard>
    )
  }

  if (error || !data) {
    return (
      <div
        role="alert"
        className="flex items-center justify-between gap-3 rounded-2xl border border-red-200 bg-red-50 px-5 py-4 text-sm text-destructive"
      >
        <span className="flex items-center gap-2.5">
          <AlertCircle className="size-4 shrink-0" />
          {error ?? "Could not load the shared keys."}
        </span>
        <button
          type="button"
          onClick={() => void refresh()}
          className="rounded-lg border border-red-200 bg-card px-3 py-1.5 text-xs font-semibold text-destructive hover:bg-red-50"
        >
          Retry
        </button>
      </div>
    )
  }

  const entries = (data.entries ?? []).filter((entry) => entry.provider === "groq")
  const usage = data.usage?.byProvider.groq
  const activeCount = usage?.activeKeyCount ?? 0
  const serverKeys = data.platform?.serverKeys.groq ?? 0
  const questions = data.platform?.dailyQuestions

  const handleAdd = async (
    provider: LlmProvider,
    apiKey: string,
    options?: { label?: string; dailyTokenLimit?: number },
  ) => {
    setFeedback(null)
    const outcome = await addKey(provider, apiKey, options)
    if (!outcome.ok) {
      setFeedback({ kind: "error", text: outcome.error })
      return false
    }
    setFeedback(
      outcome.verified
        ? { kind: "success", text: "Key added. Guests can use it now." }
        : { kind: "warning", text: "Key added, but Groq could not be reached to check it right now." },
    )
    return true
  }

  const handleRemove = async (provider: LlmProvider, keyId: string) => {
    const outcome = await removeKeyEntry(provider, keyId)
    setFeedback(outcome.ok ? { kind: "success", text: "Key removed." } : { kind: "error", text: outcome.error })
  }

  return (
    <div className="space-y-4">
      {!data.storageReady && (
        <div
          role="status"
          className="flex items-center gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-700"
        >
          <AlertCircle className="size-4 shrink-0 text-amber-600" />
          Set LLM_KEY_VAULT_KEY on the server to save keys here.
        </div>
      )}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <Stat
          label="Keys in use"
          value={String(activeCount + serverKeys)}
          detail={`${activeCount} added here, ${serverKeys} from the server environment (used last)`}
        />
        <Stat
          label="Shared questions left today"
          value={questions ? `${questions.remaining} of ${questions.limit}` : "Unavailable"}
          detail={
            questions
              ? `${questions.perKey} per key, for everyone without their own key. Resets at 5:30 AM IST.`
              : "The question counter could not be read."
          }
        />
        <Stat
          label="Tokens today"
          value={formatCompactNumber(usage?.todayTokens ?? 0)}
          detail={`${usage?.todayRequests ?? 0} requests on keys added here`}
        />
      </div>

      <LlmProviderPanel
        meta={GROQ}
        idPrefix="platform-key"
        status={data.keys.groq}
        entries={entries}
        disabled={!data.storageReady}
        busy={busyProvider === "groq"}
        busyKeyId={busyKeyId}
        onAddEntry={handleAdd}
        onUpdateEntry={async (provider, keyId, patch) => {
          const outcome = await updateKeyEntry(provider, keyId, patch)
          setFeedback(outcome.ok ? null : { kind: "error", text: outcome.error })
        }}
        onRemoveEntry={handleRemove}
        onRemoveAll={async (provider) => {
          if (entries[0]) await handleRemove(provider, entries[0].id)
        }}
        feedback={feedback}
      />

      <button
        type="button"
        onClick={() => void refresh()}
        disabled={isLoading}
        className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent disabled:opacity-50"
      >
        <RefreshCw className={`size-3.5 text-aura-cobalt ${isLoading ? "animate-spin" : ""}`} />
        Refresh
      </button>
    </div>
  )
}
