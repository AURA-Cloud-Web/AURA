"use client"

import { useEffect, useMemo, useState } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import {
  Activity,
  AlertCircle,
  Gauge,
  Layers,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-react"

import { useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmKeyEntry, LlmProvider, LlmQuota } from "@/lib/llm-keys-types"
import {
  LLM_PROVIDER_META,
  LlmProviderPanel,
  formatCompactNumber,
} from "@/components/features/settings/LlmProviderPanel"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { StatusPill, SurfaceCard } from "@/components/ui/aura-primitives"

function QuotaTile({ quota }: { quota: LlmQuota }) {
  if (quota.limit === null) {
    return (
      <SurfaceCard padding="sm" className="flex flex-col justify-between">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-quiet">
            Daily Question Limit
          </span>
          <span className="inline-flex size-7 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
            <Gauge className="size-3.5" />
          </span>
        </div>
        <p className="mt-2 text-base font-bold text-aura-navy">Unlimited</p>
        <p className="mt-1 text-[11px] leading-snug text-quiet">
          No daily question limit applies to your account.
        </p>
      </SurfaceCard>
    )
  }

  const remaining = quota.remaining ?? quota.limit
  const limit = Math.max(1, quota.limit)
  const used = Math.max(0, limit - remaining)
  const pct = Math.min(100, Math.round((remaining / limit) * 100))
  const nextLimit = quota.limits.nextKey ?? (quota.ownKey ? null : quota.limits.ownKey)
  const showsUpgradeHint = nextLimit !== null && nextLimit > quota.limit

  return (
    <SurfaceCard padding="sm" className="flex flex-col justify-between border-blue-200/80 bg-accent/50">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-aura-cobalt-hover">
          Daily Question Quota
        </span>
        <StatusPill tone={remaining === 0 ? "warning" : "blue"}>
          {quota.ownKey ? "BYOK Tier" : "Standard"}
        </StatusPill>
      </div>
      <div className="mt-1.5">
        <p className="text-sm font-bold text-aura-navy">
          {remaining} of {quota.limit} questions left today
        </p>
        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-blue-100">
          <div
            className="h-full rounded-full bg-primary transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>
      <p className="mt-1.5 text-[11px] leading-snug text-aura-slate">
        {showsUpgradeHint
          ? `Add ${quota.ownKey ? "another" : "a"} key to raise from ${quota.limit} to ${nextLimit}. Resets at 5:30 AM IST (00:00 UTC).`
          : `${used} used · Resets at 5:30 AM IST (00:00 UTC).`}
      </p>
    </SurfaceCard>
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
      <div className="flex h-[100dvh] items-center justify-center bg-aura-surface-subtle">
        <Loader2 className="size-7 animate-spin text-aura-cobalt" />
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
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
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
          className="inline-flex items-center gap-1.5 rounded-xl border border-border bg-card px-3 py-1.5 text-xs font-semibold text-aura-navy-soft transition-colors hover:border-hover-line hover:bg-accent hover:text-aura-cobalt-hover disabled:opacity-50"
        >
          <RefreshCw className={`size-3.5 text-aura-cobalt ${isLoading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      }
    >
      {isLoading && !data ? (
        <SurfaceCard padding="lg" className="flex items-center justify-center py-12">
          <Loader2 className="size-5 animate-spin text-aura-cobalt" />
          <span className="ml-2.5 text-sm text-quiet">Loading your API keys and usage…</span>
        </SurfaceCard>
      ) : error ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-red-200 bg-red-50 px-5 py-4 text-sm text-destructive"
        >
          <div className="flex items-center gap-2.5">
            <AlertCircle className="size-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void refresh()}
            className="rounded-lg border border-red-200 bg-card px-3 py-1.5 text-xs font-semibold text-destructive hover:bg-red-50"
          >
            Retry
          </button>
        </div>
      ) : data ? (
        <>
          {!data.storageReady && (
            <div
              role="status"
              className="flex items-center gap-2.5 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-700"
            >
              <AlertCircle className="size-4 shrink-0 text-amber-600" />
              Saving personal API keys is not enabled on this server yet.
            </div>
          )}

          {/* Top 4-Card Live Telemetry & Quota Ribbon */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {data.quota ? (
              <QuotaTile quota={data.quota} />
            ) : (
              <SurfaceCard padding="sm" className="flex flex-col justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-quiet">
                  Daily Question Quota
                </span>
                <p className="mt-2 text-sm font-semibold text-aura-navy">Unavailable</p>
                <p className="mt-1 text-[11px] text-quiet">
                  Quota metrics will appear once chat service responds.
                </p>
              </SurfaceCard>
            )}

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-quiet">
                  Tokens Today
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-accent text-aura-cobalt">
                  <Activity className="size-3.5" />
                </span>
              </div>
              <p className="mt-1.5 text-xl font-bold tracking-tight text-aura-navy">
                {formatCompactNumber(todayTokens)}
              </p>
              <p className="mt-1 text-[11px] text-quiet">
                {todayRequests} {todayRequests === 1 ? "request" : "requests"} today · Resets UTC midnight
              </p>
            </SurfaceCard>

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-quiet">
                  All-Time Token Usage
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                  <Sparkles className="size-3.5" />
                </span>
              </div>
              <p className="mt-1.5 text-xl font-bold tracking-tight text-aura-navy">
                {formatCompactNumber(totalTokens)}
              </p>
              <p className="mt-1 text-[11px] text-quiet">
                {formatCompactNumber(promptTokens)} input · {formatCompactNumber(completionTokens)} output
              </p>
            </SurfaceCard>

            <SurfaceCard padding="sm" className="flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-quiet">
                  Active Key Pool
                </span>
                <span className="inline-flex size-7 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
                  <Layers className="size-3.5" />
                </span>
              </div>
              <div className="mt-1.5 flex items-baseline gap-2">
                <p className="text-xl font-bold tracking-tight text-aura-navy">
                  {activeKeyCount}
                </p>
                <span className="text-xs font-medium text-quiet">
                  ({groqActive} Groq · {geminiActive} Gemini)
                </span>
              </div>
              <p className="mt-1 text-[11px] text-quiet">
                {activeKeyCount >= 2
                  ? "When one key hits its limit, AURA moves to the next."
                  : "Add a backup key so AURA can switch when one hits its limit."}
              </p>
            </SurfaceCard>
          </div>

          {/* 2-Column Side-by-Side Provider Workspace */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {LLM_PROVIDER_META.map((meta) => (
              <LlmProviderPanel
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
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card/80 px-4 py-2.5 text-[11px] text-quiet">
            <div className="flex items-center gap-2">
              <ShieldCheck className="size-3.5 shrink-0 text-aura-cobalt" />
              <span>
                Keys are Fernet-encrypted at rest and never shown again (only the last 4 characters).
                Your keys count against your own provider account and can be paused or removed anytime.
              </span>
            </div>
            <div className="flex items-center gap-3 font-medium text-aura-cobalt">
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
