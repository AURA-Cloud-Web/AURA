"use client"

import { useCallback, useEffect, useRef, useState } from "react"

import type { LlmKeysResponse, LlmProvider } from "@/lib/llm-keys-types"

type LoadState = "loading" | "ready" | "error"

async function readError(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => null)) as { error?: unknown } | null
  return typeof body?.error === "string" && body.error ? body.error : fallback
}

/**
 * Settings > API keys. Keys are write-only from the browser's point of view: the
 * server returns only whether one is saved and its last four characters.
 */
export function useLlmKeys({ enabled = true } = {}) {
  const [data, setData] = useState<LlmKeysResponse | null>(null)
  const [state, setState] = useState<LoadState>("loading")
  const [busy, setBusy] = useState<LlmProvider | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    void (async () => {
      try {
        const res = await fetch("/api/settings/llm-keys", { cache: "no-store" })
        if (!res.ok) throw new Error(await readError(res, "Could not load your API key settings."))
        const json = (await res.json()) as LlmKeysResponse
        if (cancelled) return
        setData(json)
        setState("ready")
      } catch (err) {
        if (cancelled) return
        setError(err instanceof Error ? err.message : "Could not load your API key settings.")
        setState("error")
      }
    })()
    return () => {
      cancelled = true
    }
  }, [enabled])

  /** Runs a PUT/DELETE; resolves to the fresh server state, or null on failure (error is set). */
  const mutate = useCallback(
    async (provider: LlmProvider, init: RequestInit, failure: string): Promise<LlmKeysResponse | null> => {
      setBusy(provider)
      setError(null)
      setNotice(null)
      try {
        const res = await fetch(`/api/settings/llm-keys/${provider}`, init)
        if (!res.ok) throw new Error(await readError(res, failure))
        const json = (await res.json()) as LlmKeysResponse
        if (mounted.current) setData(json)
        return json
      } catch (err) {
        if (mounted.current) setError(err instanceof Error ? err.message : failure)
        return null
      } finally {
        if (mounted.current) setBusy(null)
      }
    },
    [],
  )

  /** Resolves true when the key was saved (even if the provider could not verify it right now). */
  const save = useCallback(
    async (provider: LlmProvider, apiKey: string): Promise<boolean> => {
      const result = await mutate(
        provider,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ apiKey: apiKey.trim() }),
        },
        "Could not save your API key.",
      )
      if (!result) return false
      if (mounted.current) {
        setNotice(
          result.verified === false
            ? "Key saved, but the provider could not be reached to check it. If chat reports a problem with it, save it again."
            : "Key saved. AURA will use it for your questions.",
        )
      }
      return true
    },
    [mutate],
  )

  const remove = useCallback(
    async (provider: LlmProvider): Promise<boolean> => {
      const result = await mutate(provider, { method: "DELETE" }, "Could not remove your API key.")
      if (result && mounted.current) setNotice("Key removed.")
      return result !== null
    },
    [mutate],
  )

  return { data, state, busy, error, notice, save, remove }
}
