"use client"

import { useState } from "react"
import { AlertCircle, RefreshCw } from "lucide-react"

import {
  LLM_PROVIDER_META,
  LlmProviderPanel,
  formatCompactNumber,
  type LlmProviderMeta,
} from "@/components/features/settings/LlmProviderPanel"
import { Button } from "@/components/ui/button"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { ErrorNotice, Stats } from "@/components/ui/aura-primitives"
import { PLATFORM_KEYS_API, useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmProvider } from "@/lib/llm-keys-types"

type Feedback = { kind: "success" | "warning" | "error"; text: string }

const SHARED: Record<LlmProvider, Pick<LlmProviderMeta, "name" | "tagline">> = {
  groq: {
    name: "Shared Groq keys",
    tagline: "Used for guests and anyone signed in without their own key. Keys are tried from top to bottom.",
  },
  gemini: {
    name: "Shared Gemini keys",
    tagline:
      "Used for long answers and when the Groq keys reach their daily limit. Google may use questions sent with a free key to improve its products, so use a project with billing on.",
  },
}

/** Admin view of the keys shared by everyone who has not saved their own. */
export function PlatformKeysManager() {
  const { data, isLoading, error, busyProvider, busyKeyId, refresh, addKey, updateKeyEntry, removeKeyEntry } =
    useLlmKeys(true, PLATFORM_KEYS_API)
  const [feedback, setFeedback] = useState<Partial<Record<LlmProvider, Feedback | null>>>({})

  if (isLoading && !data) {
    return (
      <CardsSkeleton label="Loading shared keys…" count={2} cardClassName="h-64" />
    )
  }

  if (error || !data) {
    return (
      <ErrorNotice onRetry={() => void refresh()}>{error ?? "Could not load the shared keys."}</ErrorNotice>
    )
  }

  const usage = data.usage
  const activeCount = usage?.activeKeyCount ?? 0
  const serverKeys = (data.platform?.serverKeys.groq ?? 0) + (data.platform?.serverKeys.gemini ?? 0)
  const questions = data.platform?.dailyQuestions

  const show = (provider: LlmProvider, next: Feedback | null) =>
    setFeedback((prev) => ({ ...prev, [provider]: next }))

  const handleAdd = async (
    provider: LlmProvider,
    apiKey: string,
    options?: { label?: string; dailyTokenLimit?: number },
  ) => {
    show(provider, null)
    const outcome = await addKey(provider, apiKey, options)
    if (!outcome.ok) {
      show(provider, { kind: "error", text: outcome.error })
      return false
    }
    show(
      provider,
      outcome.verified
        ? { kind: "success", text: "Key added. Guests can use it now." }
        : { kind: "warning", text: "Key added, but the provider could not be reached to check it right now." },
    )
    return true
  }

  const handleRemove = async (provider: LlmProvider, keyId: string) => {
    const outcome = await removeKeyEntry(provider, keyId)
    show(provider, outcome.ok ? { kind: "success", text: "Key removed." } : { kind: "error", text: outcome.error })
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

      <Stats
        items={[
          {
            label: "Keys in use",
            value: activeCount + serverKeys,
            note: `${activeCount} added here, ${serverKeys} set on the server and used last`,
          },
          {
            label: "Shared questions left today",
            value: questions ? `${questions.remaining} of ${questions.limit}` : "Unavailable",
            note: questions
              ? `${questions.perKey} per Groq or Gemini key, whichever has more. For people without their own key. Starts again at 5:30 AM IST.`
              : "The question counter could not be read.",
          },
          {
            label: "Tokens today",
            value: formatCompactNumber(usage?.todayTokens ?? 0),
            note: `${usage?.todayRequests ?? 0} requests on keys added here`,
          },
        ]}
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        {LLM_PROVIDER_META.map((meta) => {
          const entries = (data.entries ?? []).filter((entry) => entry.provider === meta.id)
          return (
            <LlmProviderPanel
              key={meta.id}
              meta={{ ...meta, ...SHARED[meta.id] }}
              idPrefix="platform-key"
              status={data.keys[meta.id]}
              entries={entries}
              disabled={!data.storageReady}
              busy={busyProvider === meta.id}
              busyKeyId={busyKeyId}
              onAddEntry={handleAdd}
              onUpdateEntry={async (provider, keyId, patch) => {
                const outcome = await updateKeyEntry(provider, keyId, patch)
                show(provider, outcome.ok ? null : { kind: "error", text: outcome.error })
              }}
              onRemoveEntry={handleRemove}
              onRemoveAll={async (provider) => {
                if (entries[0]) await handleRemove(provider, entries[0].id)
              }}
              feedback={feedback[meta.id] ?? null}
            />
          )
        })}
      </div>

      <Button variant="outline" size="sm"
        onClick={() => void refresh()}
        disabled={isLoading}

      >
        <RefreshCw className={`${isLoading ? "animate-spin" : ""}`} />
        Refresh
      </Button>
    </div>
  )
}
