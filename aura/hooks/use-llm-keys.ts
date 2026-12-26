"use client"

import { useCallback, useEffect, useState } from "react"

import type {
  LlmKeyEntry,
  LlmKeysState,
  LlmProvider,
  SaveKeyResponse,
  UpdateKeyEntryPatch,
} from "@/lib/llm-keys-types"

export type SaveOutcome =
  | { ok: true; verified: boolean; message: string }
  | { ok: false; error: string }

export const USER_KEYS_API = "/api/settings/llm-keys"
export const PLATFORM_KEYS_API = "/api/admin/llm-keys"

function toState(payload: LlmKeysState): LlmKeysState {
  return {
    keys: payload.keys,
    entries: payload.entries,
    usage: payload.usage,
    quota: payload.quota,
    platformFallback: payload.platformFallback,
    storageReady: payload.storageReady,
    platform: payload.platform,
  }
}

/** The list as it will look after a change to one key. */
function patchEntry(entry: LlmKeyEntry, provider: LlmProvider, keyId: string, patch: UpdateKeyEntryPatch): LlmKeyEntry {
  if (entry.id !== keyId) {
    return patch.isPrimary && entry.provider === provider ? { ...entry, isPrimary: false } : entry
  }
  const { clearDailyLimit, ...fields } = patch
  return { ...entry, ...fields, ...(clearDailyLimit ? { dailyTokenLimit: null } : {}) }
}

export type ActionOutcome = { ok: true } | { ok: false; error: string }

/**
 * Loads and mutates saved Gemini / Groq API keys (including multi-key entries,
 * per-key limits, and real token usage telemetry): the signed-in user's own by
 * default, or the shared keys admins manage with PLATFORM_KEYS_API.
 *
 * The raw key only travels in the PUT/POST body; the server never echoes it back.
 */
export function useLlmKeys(enabled: boolean, api: string = USER_KEYS_API) {
  const [data, setData] = useState<LlmKeysState | null>(null)
  const [isLoading, setIsLoading] = useState(enabled)
  const [error, setError] = useState<string | null>(null)
  const [busyProvider, setBusyProvider] = useState<LlmProvider | null>(null)
  const [busyKeyId, setBusyKeyId] = useState<string | null>(null)

  /** Shows a change to the entries at once. Returns the way back if it is not saved. */
  const showEntries = useCallback(
    (change: (entries: LlmKeyEntry[]) => LlmKeyEntry[]) => {
      const before = data?.entries
      if (!before) return () => {}
      setData((prev) => prev && { ...prev, entries: change(prev.entries ?? []) })
      return () => setData((prev) => prev && { ...prev, entries: before })
    },
    [data?.entries],
  )

  const refresh = useCallback(async () => {
    setIsLoading(true)
    setError(null)
    try {
      const res = await fetch(api, { cache: "no-store" })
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
  }, [api])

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
        const res = await fetch(`${api}/${provider}`, {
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
        setData(toState(payload))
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
    [api],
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
        const res = await fetch(`${api}/${provider}`, {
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
        setData(toState(payload))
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
    [api],
  )

  const updateKeyEntry = useCallback(
    async (
      provider: LlmProvider,
      keyId: string,
      patch: UpdateKeyEntryPatch,
    ): Promise<ActionOutcome> => {
      setBusyKeyId(keyId)
      const undo = showEntries((entries) => entries.map((e) => patchEntry(e, provider, keyId, patch)))
      try {
        const res = await fetch(
          `${api}/${provider}/${encodeURIComponent(keyId)}`,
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
          undo()
          return { ok: false, error: payload?.error || "Could not update this key." }
        }
        setData(toState(payload))
        return { ok: true }
      } catch {
        undo()
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyKeyId(null)
      }
    },
    [api, showEntries],
  )

  const removeKeyEntry = useCallback(
    async (provider: LlmProvider, keyId: string): Promise<ActionOutcome> => {
      setBusyKeyId(keyId)
      const undo = showEntries((entries) => entries.filter((e) => e.id !== keyId))
      try {
        const res = await fetch(
          `${api}/${provider}/${encodeURIComponent(keyId)}`,
          { method: "DELETE" },
        )
        const payload = (await res.json().catch(() => null)) as
          | (LlmKeysState & { error?: string })
          | null
        if (!res.ok || !payload?.keys) {
          undo()
          return { ok: false, error: payload?.error || "Could not remove this key." }
        }
        setData(toState(payload))
        return { ok: true }
      } catch {
        undo()
        return { ok: false, error: "Could not reach the server. Please try again." }
      } finally {
        setBusyKeyId(null)
      }
    },
    [api, showEntries],
  )

  const removeKey = useCallback(async (provider: LlmProvider): Promise<ActionOutcome> => {
    setBusyProvider(provider)
    try {
      const res = await fetch(`${api}/${provider}`, { method: "DELETE" })
      const payload = (await res.json().catch(() => null)) as
        | (LlmKeysState & { error?: string })
        | null
      if (!res.ok || !payload?.keys) {
        return { ok: false, error: payload?.error || "Could not remove this key." }
      }
      setData(toState(payload))
      return { ok: true }
    } catch {
      return { ok: false, error: "Could not reach the server. Please try again." }
    } finally {
      setBusyProvider(null)
    }
  }, [api])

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
