"use client"

import Link from "next/link"
import { useEffect, useState } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  Loader2,
  Trash2,
} from "lucide-react"

import { useLlmKeys } from "@/hooks/use-llm-keys"
import type { LlmKeyStatus, LlmProvider, LlmQuota } from "@/lib/llm-keys-types"

const PROVIDERS: Array<{
  id: LlmProvider
  name: string
  blurb: string
  getKeyUrl: string
  getKeyLabel: string
  placeholder: string
}> = [
  {
    id: "groq",
    name: "Groq",
    blurb: "Recommended first. One Groq key can both plan and answer your questions.",
    getKeyUrl: "https://console.groq.com/keys",
    getKeyLabel: "Get a Groq key",
    placeholder: "gsk_…",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    blurb: "Use Gemini on its own or add it alongside Groq for answers.",
    getKeyUrl: "https://aistudio.google.com/apikey",
    getKeyLabel: "Get a Gemini key",
    placeholder: "AIza…",
  },
]

function QuotaSummary({ quota }: { quota: LlmQuota }) {
  if (quota.limit === null) {
    return <p className="text-sm text-neutral-300">No daily question limit applies to your account.</p>
  }
  const { noKey, ownKey } = quota.limits
  return (
    <div className="space-y-1">
      <p className="text-sm font-semibold text-neutral-100">
        {quota.remaining ?? quota.limit} of {quota.limit} questions left today
      </p>
      <p className="text-xs leading-relaxed text-neutral-400">
        {quota.ownKey
          ? "You are using your own key, which raises your daily limit."
          : noKey !== null && ownKey !== null
            ? `Add your own key below to raise your daily limit from ${noKey} to ${ownKey}.`
            : "Add your own key below to raise your daily limit."}{" "}
        The count resets at 5:30 AM IST (00:00 UTC).
      </p>
    </div>
  )
}

function KeyCard({
  provider,
  status,
  busy,
  disabled,
  onSave,
  onRemove,
}: {
  provider: (typeof PROVIDERS)[number]
  status: LlmKeyStatus
  busy: boolean
  disabled: boolean
  onSave: (apiKey: string) => Promise<boolean>
  onRemove: () => Promise<boolean>
}) {
  const [value, setValue] = useState("")
  const trimmed = value.trim()

  return (
    <section className="rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-neutral-100 sm:text-base">{provider.name}</h2>
          <p className="mt-1 text-xs leading-relaxed text-neutral-400 sm:text-sm">{provider.blurb}</p>
        </div>
        {status.set ? (
          <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300">
            <CheckCircle2 className="size-3.5" /> Saved ····{status.hint}
          </span>
        ) : null}
      </div>

      <label className="mt-4 block text-xs font-medium text-neutral-300" htmlFor={`key-${provider.id}`}>
        {status.set ? "Replace key" : "API key"}
      </label>
      <input
        id={`key-${provider.id}`}
        type="password"
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder={provider.placeholder}
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        disabled={disabled || busy}
        className="mt-1.5 w-full rounded-xl border border-theme-gray-light bg-theme-black/40 px-3 py-2.5 font-mono text-sm text-neutral-100 placeholder:text-neutral-600 focus:border-theme-yellow focus:outline-none disabled:opacity-50"
      />

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={disabled || busy || trimmed.length < 16}
          onClick={async () => {
            if (await onSave(trimmed)) setValue("")
          }}
          className="inline-flex items-center gap-2 rounded-xl bg-theme-yellow px-4 py-2 text-sm font-semibold text-black transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? <Loader2 className="size-4 animate-spin" /> : <KeyRound className="size-4" />}
          {status.set ? "Update key" : "Save key"}
        </button>

        {status.set ? (
          <button
            type="button"
            disabled={disabled || busy}
            onClick={() => void onRemove()}
            className="inline-flex items-center gap-2 rounded-xl border border-theme-gray-light px-4 py-2 text-sm font-medium text-neutral-300 transition-colors hover:border-theme-red hover:text-theme-red disabled:opacity-40"
          >
            <Trash2 className="size-4" /> Remove
          </button>
        ) : null}

        <a
          href={provider.getKeyUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="ml-auto inline-flex items-center gap-1.5 text-xs text-neutral-400 underline-offset-2 hover:text-neutral-200 hover:underline"
        >
          {provider.getKeyLabel} <ExternalLink className="size-3" />
        </a>
      </div>
    </section>
  )
}

export default function ApiKeysSettingsPage() {
  const { data: session, status: sessionStatus } = useSession()
  const router = useRouter()
  const isGuest = session?.user?.role === "guest"
  const { data, state, busy, error, notice, save, remove } =
    useLlmKeys({ enabled: sessionStatus === "authenticated" && !isGuest })

  useEffect(() => {
    if (sessionStatus === "unauthenticated" || isGuest) router.push("/login")
  }, [sessionStatus, isGuest, router])

  if (sessionStatus === "loading" || sessionStatus === "unauthenticated" || isGuest) {
    return (
      <div className="flex h-screen items-center justify-center bg-theme-black">
        <Loader2 className="size-8 animate-spin text-theme-yellow" />
      </div>
    )
  }

  const storageOff = data !== null && !data.storageReady

  return (
    <div className="relative min-h-screen bg-theme-black px-4 py-10 text-neutral-100 sm:px-6 lg:px-8">
      <div className="relative z-10 mx-auto w-full max-w-xl md:max-w-3xl">
        <div className="mb-6 flex items-center justify-between">
          <Link
            href="/settings"
            className="inline-flex items-center gap-2 rounded-xl border border-theme-gray-light bg-theme-gray px-4 py-2 text-xs font-semibold text-neutral-300 transition-colors hover:text-white"
          >
            <ArrowLeft className="size-3.5" /> Settings
          </Link>
          <span className="font-mono text-xs text-neutral-500">API KEYS</span>
        </div>

        <h1 className="flex items-center gap-2.5 text-2xl font-black tracking-tight sm:text-3xl">
          <KeyRound className="size-7 text-theme-yellow" /> Your API keys
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-neutral-400">
          Add a provider key for a higher daily question limit. With both keys, AURA prefers Groq for planning
          and Gemini for answers.
        </p>

        {state === "loading" ? (
          <div className="mt-10 flex justify-center">
            <Loader2 className="size-6 animate-spin text-theme-yellow" />
          </div>
        ) : null}

        {state === "error" ? (
          <div role="alert" className="mt-6 flex items-start gap-3 rounded-2xl border border-theme-red/40 bg-theme-red/10 p-4 text-sm text-neutral-200">
            <AlertTriangle className="mt-0.5 size-4 shrink-0 text-theme-red" />
            <span>{error ?? "Could not load your API key settings."}</span>
          </div>
        ) : null}

        {data ? (
          <div className="mt-6 space-y-4">
            {data.quota ? (
              <div className="rounded-2xl border border-theme-gray-light bg-theme-gray/80 p-5">
                <QuotaSummary quota={data.quota} />
              </div>
            ) : null}

            {storageOff ? (
              <div role="status" className="flex items-start gap-3 rounded-2xl border border-theme-yellow/40 bg-theme-yellow/10 p-4 text-sm text-neutral-200">
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-theme-yellow" />
                <span>Saving personal API keys is not enabled on this server yet.</span>
              </div>
            ) : null}

            {error ? (
              <div role="alert" className="flex items-start gap-3 rounded-2xl border border-theme-red/40 bg-theme-red/10 p-4 text-sm text-neutral-200">
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-theme-red" />
                <span>{error}</span>
              </div>
            ) : null}

            {notice ? (
              <div role="status" className="flex items-start gap-3 rounded-2xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-sm text-neutral-200">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-300" />
                <span>{notice}</span>
              </div>
            ) : null}

            {PROVIDERS.map((p) => (
              <KeyCard
                key={p.id}
                provider={p}
                status={data.keys[p.id]}
                busy={busy === p.id}
                disabled={storageOff || busy !== null}
                onSave={(apiKey) => save(p.id, apiKey)}
                onRemove={() => remove(p.id)}
              />
            ))}

            <p className="px-1 text-xs leading-relaxed text-neutral-500">
              Your key is encrypted before it is stored and is never shown again, only its last four characters.
              It is used only to send your own questions to the provider you saved it for. If you save a key,
              your questions use only your key, so they count against your provider account instead of AURA&apos;s.
              Remove it at any time. On its free tier, Google may use your prompts and answers to improve its
              products. Avoid sending sensitive details.{" "}
              <a className="underline" href="https://ai.google.dev/gemini-api/terms">Gemini API terms</a>
              {" · "}
              <a className="underline" href="https://console.groq.com/docs/your-data">Groq data policy</a>
            </p>
          </div>
        ) : null}
      </div>
    </div>
  )
}
