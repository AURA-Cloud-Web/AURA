"use client"

import { useCallback, useEffect, useState } from "react"

import type {
  LlmKeysState,
  LlmProvider,
  SaveKeyResponse,
  UpdateKeyEntryPatch,
} from "@/lib/llm-keys-types"

export type SaveOutcome =
  | { ok: true; verified: boolean; message: string }
  | { ok: false; error: string }

export type ActionOutcome = { ok: true } | { ok: false; error: string }

/**
 * Loads and mutates the signed-in user's saved Gemini / Groq API keys (including
 * multi-key entries, per-key limits, and real token usage telemetry).
 *
 * The raw key only travels in the PUT/POST body; the server never echoes it back.
 */
export function useLlmKeys(enabled: boolean) {
  const [data, setData] = useState<LlmKeysState | null>(null)
  const [isLoading, setIsLoading] = useState(enabled)
  const [error, setError] = useState<string | null>(null)
  const [busyProvider, setBusyProvider] = useState<LlmProvider | null>(null)
  const [busyKeyId, setBusyKeyId] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    setIsLoading(true)
    setError(null)
    try {
      const res = await fetch("/api/settings/llm-keys", { cache: "no-store" })
      const payload = await res.json().catch(() => null)
      if (!res.ok) {
        setError(payload?.error || "Could not load your API keys.")
        return
      }
      setData(payload as LlmKeysState)
    } catch {
      setError("Could not reach the server. Please try again.")
    } finally {
      setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    if (enabled) void refresh()
  }, [enabled, refresh])

  const saveKey = useCallback(
    async (
      provider: LlmProvider,
      apiKey: string,
      label?: string,
      dailyTokenLimit?: number,
    ): Promise<SaveOutcome> => {
      setBusyProvider(provider)
      try {
        const body: Record<string, unknown> = { apiKey }
        if (label && label.trim()) body.label = label.trim()
        if (
          typeof dailyTokenLimit === "number" &&
          Number.isFinite(dailyTokenLimit) &&
          dailyTokenLimit > 0
        ) {
          body.dailyTokenLimit = Math.floor(dailyTokenLimit)
        }
        const res = await fetch(`/api/settings/llm-keys/${provider}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        })
        const payload = (await res.json().catch(() => null)) as
          | (SaveKeyResponse & { error?: string })
          | null
        if (!res.ok || !payload?.keys) {
          return { ok: false, error: payload?.error || "Could not save this key." }
        }
        setData({
          keys: payload.keys,
          entries: payload.entries,
          usage: payload.usage,
          quota: payload.quota,
          platformFallback: payload.platformFallback,
          storageReady: payload.storageReady,
        })
        return {
          ok: true,
          verified: payload.verified !== false,
          message: payload.message || "Key saved.",
        }
      } catch {
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyProvider(null)
      }
    },
    [],
  )

  const addKey = useCallback(
    async (
      provider: LlmProvider,
      apiKey: string,
      options?: { label?: string; dailyTokenLimit?: number },
    ): Promise<SaveOutcome> => {
      setBusyProvider(provider)
      try {
        const body: Record<string, unknown> = { apiKey }
        if (options?.label?.trim()) body.label = options.label.trim()
        if (
          typeof options?.dailyTokenLimit === "number" &&
          Number.isFinite(options.dailyTokenLimit) &&
          options.dailyTokenLimit > 0
        ) {
          body.dailyTokenLimit = Math.floor(options.dailyTokenLimit)
        }
        const res = await fetch(`/api/settings/llm-keys/${provider}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        })
        const payload = (await res.json().catch(() => null)) as
          | (SaveKeyResponse & { error?: string })
          | null
        if (!res.ok || !payload?.keys) {
          return { ok: false, error: payload?.error || "Could not add this key." }
        }
        setData({
          keys: payload.keys,
          entries: payload.entries,
          usage: payload.usage,
          quota: payload.quota,
          platformFallback: payload.platformFallback,
          storageReady: payload.storageReady,
        })
        return {
          ok: true,
          verified: payload.verified !== false,
          message: payload.message || "Key added.",
        }
      } catch {
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyProvider(null)
      }
    },
    [],
  )

  const updateKeyEntry = useCallback(
    async (
      provider: LlmProvider,
      keyId: string,
      patch: UpdateKeyEntryPatch,
    ): Promise<ActionOutcome> => {
      setBusyKeyId(keyId)
      try {
        const res = await fetch(
          `/api/settings/llm-keys/${provider}/${encodeURIComponent(keyId)}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(patch),
          },
        )
        const payload = (await res.json().catch(() => null)) as
          | (LlmKeysState & { error?: string })
          | null
        if (!res.ok || !payload?.keys) {
          return { ok: false, error: payload?.error || "Could not update this key." }
        }
        setData({
          keys: payload.keys,
          entries: payload.entries,
          usage: payload.usage,
          quota: payload.quota,
          platformFallback: payload.platformFallback,
          storageReady: payload.storageReady,
        })
        return { ok: true }
      } catch {
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyKeyId(null)
      }
    },
    [],
  )

  const removeKeyEntry = useCallback(
    async (provider: LlmProvider, keyId: string): Promise<ActionOutcome> => {
      setBusyKeyId(keyId)
      try {
        const res = await fetch(
          `/api/settings/llm-keys/${provider}/${encodeURIComponent(keyId)}`,
          { method: "DELETE" },
        )
        const payload = (await res.json().catch(() => null)) as
          | (LlmKeysState & { error?: string })
          | null
        if (!res.ok || !payload?.keys) {
          return { ok: false, error: payload?.error || "Could not remove this key." }
        }
        setData({
          keys: payload.keys,
          entries: payload.entries,
          usage: payload.usage,
          quota: payload.quota,
          platformFallback: payload.platformFallback,
          storageReady: payload.storageReady,
        })
        return { ok: true }
      } catch {
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyKeyId(null)
      }
    },
    [],
  )

  const removeKey = useCallback(async (provider: LlmProvider): Promise<ActionOutcome> => {
    setBusyProvider(provider)
    try {
      const res = await fetch(`/api/settings/llm-keys/${provider}`, { method: "DELETE" })
      const payload = (await res.json().catch(() => null)) as
        | (LlmKeysState & { error?: string })
        | null
      if (!res.ok || !payload?.keys) {
        return { ok: false, error: payload?.error || "Could not remove this key." }
      }
      setData({
        keys: payload.keys,
        entries: payload.entries,
        usage: payload.usage,
        quota: payload.quota,
        platformFallback: payload.platformFallback,
        storageReady: payload.storageReady,
      })
      return { ok: true }
    } catch {
      return { ok: false, error: "Could not reach the server. Please try again." }
    } finally {
      setBusyProvider(null)
    }
  }, [])

  return {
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
  }
}
