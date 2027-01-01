"use client"

import { useEffect, useMemo, useState } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import { AlertCircle, RefreshCw } from "lucide-react"

import { ErrorNotice, SurfaceCard } from "@/components/ui/aura-primitives"
import { Button } from "@/components/ui/button"
import { PageLoading } from "@/components/ui/page-loading"
import { CardsSkeleton } from "@/components/ui/skeleton"
import { useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmKeyEntry, LlmProvider, LlmQuota } from "@/lib/llm-keys-types"
import {
  LLM_PROVIDER_META,
  LlmProviderPanel,
  formatCompactNumber,
} from "@/components/features/settings/LlmProviderPanel"
import { WorkspaceShell } from "@/components/ui/workspace-shell"

/** The one number people come here for, and how to make it bigger. */
function DailyLimit({ quota }: { quota: LlmQuota | null | undefined }) {
  if (!quota) {
    return (
      <div>
        <p className="text-xl font-semibold tracking-tight text-foreground">Daily limit unavailable</p>
        <p className="mt-1 text-sm text-aura-slate">It appears when the chat service answers.</p>
      </div>
    )
  }
  if (quota.limit === null) {
    return (
      <div>
        <p className="text-xl font-semibold tracking-tight text-foreground">No daily limit</p>
        <p className="mt-1 text-sm text-aura-slate">Ask as many questions as you want.</p>
      </div>
    )
  }

  const remaining = quota.remaining ?? quota.limit
  const limit = Math.max(1, quota.limit)
  const pct = Math.min(100, Math.round((remaining / limit) * 100))
  const nextLimit = quota.limits.nextKey ?? (quota.ownKey ? null : quota.limits.ownKey)
  const showsUpgradeHint = nextLimit !== null && nextLimit > quota.limit

  return (
    <div>
      <p className="text-xl font-semibold tracking-tight text-foreground">
        {remaining} of {quota.limit} questions left today
      </p>
      <div aria-hidden="true" className="mt-3 h-2 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-primary transition-all duration-300" style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-3 text-sm text-aura-slate">
        {showsUpgradeHint ? `Add ${quota.ownKey ? "another" : "your own"} key to ask ${nextLimit} a day. ` : ""}
        The count starts again at 5:30 am IST.
      </p>
    </div>
  )
}

function Figure({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-2.5 sm:block sm:px-5 sm:py-1">
      <dt className="text-sm text-aura-slate">{label}</dt>
      <dd className="text-right sm:mt-0.5 sm:text-left">
        <span className="block text-lg font-semibold tabular-nums tracking-tight text-foreground">{value}</span>
        <span className="block text-xs text-quiet">{detail}</span>
      </dd>
    </div>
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
    return <PageLoading />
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
        ? { kind: "success", text: "Key added. AURA uses it when another one is full." }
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

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings/api-keys"
      title="API keys and limits"
      subtitle="Manage your API keys and daily question limit."
      showCalendarSettings={hasCalendarSettings}
      showPulse={role === "student"}
      contentClassName="max-w-5xl space-y-5"
      headerActions={
        <Button variant="ghost" size="icon" onClick={() => void refresh()} disabled={isLoading} aria-label="Refresh" className="size-10 rounded-full">
          <RefreshCw aria-hidden="true" className={isLoading ? "animate-spin" : undefined} />
        </Button>
      }
    >
      {isLoading && !data ? (
        <CardsSkeleton label="Loading your API keys and usage…" cardClassName="h-56" />
      ) : error ? (
        <ErrorNotice onRetry={() => void refresh()}>{error}</ErrorNotice>
      ) : data ? (
        <>
          {!data.storageReady && (
            <div
              role="status"
              className="flex items-center gap-2.5 rounded-xl bg-amber-50 px-4 py-3 text-sm font-medium text-amber-800"
            >
              <AlertCircle className="size-4 shrink-0" />
              Saving personal API keys is not enabled on this server yet.
            </div>
          )}

          <SurfaceCard className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] lg:items-center">
            <DailyLimit quota={data.quota} />
            <dl className="divide-y divide-border border-t border-border max-sm:pt-1 sm:grid sm:grid-cols-3 sm:divide-x sm:divide-y-0 sm:pt-4 lg:border-l lg:border-t-0 lg:pt-0">
              <Figure
                label="Tokens today"
                value={formatCompactNumber(todayTokens)}
                detail={`${todayRequests} ${todayRequests === 1 ? "request" : "requests"}`}
              />
              <Figure
                label="Tokens in total"
                value={formatCompactNumber(totalTokens)}
                detail={`${formatCompactNumber(promptTokens)} in, ${formatCompactNumber(completionTokens)} out`}
              />
              <Figure
                label="Keys in use"
                value={String(activeKeyCount)}
                detail={activeKeyCount >= 2 ? "AURA switches when one is full" : activeKeyCount === 1 ? "Add one more as a backup" : "AURA uses the shared keys"}
              />
            </dl>
          </SurfaceCard>

          {data.storageReady && !(data.keys.gemini.set && data.keys.groq.set) ? (
            <p className="text-sm leading-relaxed text-aura-slate">
              For best results, we recommend adding both Gemini and Groq API keys.
              AURA can switch providers if one reaches its limit.
            </p>
          ) : null}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {LLM_PROVIDER_META.map((meta) => (
              <LlmProviderPanel
                key={meta.id}
                meta={meta}
                showGuide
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

          <p className="max-w-prose text-pretty text-sm text-aura-slate">
            Your keys are encrypted and never shown again, only their last 4 characters. Questions you ask with them count
            on your own Groq or Google account. Read the{" "}
            <a href="https://ai.google.dev/gemini-api/terms" target="_blank" rel="noopener noreferrer" className="font-medium text-aura-cobalt underline underline-offset-2">
              Gemini API terms
            </a>{" "}
            and the{" "}
            <a href="https://console.groq.com/docs/your-data" target="_blank" rel="noopener noreferrer" className="font-medium text-aura-cobalt underline underline-offset-2">
              Groq data policy
            </a>
            .
          </p>
        </>
      ) : null}
    </WorkspaceShell>
  )
}
