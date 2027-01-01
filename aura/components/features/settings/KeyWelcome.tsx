"use client"

import Link from "next/link"
import { usePathname } from "next/navigation"
import { useSession } from "next-auth/react"
import { useEffect, useState } from "react"
import { KeyRound, X } from "lucide-react"
import { Button, buttonVariants } from "@/components/ui/button"
import { Dialog } from "@/components/ui/dialog"
import { chatStorageScope } from "@/lib/auth/chat-storage"
import type { LlmKeysState } from "@/lib/llm-keys-types"
import { USER_KEYS_API } from "@/hooks/use-llm-keys"

export function KeyWelcome() {
  const { data, status } = useSession()
  const path = usePathname()
  const user = data?.user
  if (status !== "authenticated" || !user?.erpId || user.twoFactorPending ||
      (user.role !== "student" && user.role !== "faculty") ||
      path === "/login" || path === "/two-factor" || path === "/settings/api-keys") return null

  const storageKey = `aura-key-welcome-v1:${encodeURIComponent(chatStorageScope(user))}`
  return <KeyOffer key={storageKey} storageKey={storageKey} registered={user.newRegistration === true} />
}

function KeyOffer({ storageKey, registered }: { storageKey: string; registered: boolean }) {
  const [offer, setOffer] = useState<{ current: number; next: number } | null>(null)

  useEffect(() => {
    // Only an explicit reminder can outlive the registration session.
    try {
      const saved = localStorage.getItem(storageKey)
      if (saved === "done" || (saved === null && !registered)) return
      if (Number(saved) > Date.now()) return
    } catch {
      return
    }

    const controller = new AbortController()
    async function checkLimit() {
      try {
        const response = await fetch(USER_KEYS_API, { cache: "no-store", signal: controller.signal })
        if (!response.ok) return
        const data: LlmKeysState = await response.json()
        const quota = data.quota
        if (controller.signal.aborted || !data.storageReady || !quota) return
        const next = quota.limits.nextKey ?? quota.limits.ownKey
        if (quota.ownKey || data.entries?.length || data.keys.groq.set || data.keys.gemini.set ||
            quota.limit === null || next === null || next <= quota.limit) {
          localStorage.setItem(storageKey, "done")
          return
        }
        setOffer({ current: quota.limit, next })
      } catch {
        // Setup is optional. Keep sign-in usable when settings are unavailable.
      }
    }
    void checkLimit()
    return () => controller.abort()
  }, [registered, storageKey])

  function dismiss(remind = false) {
    setOffer(null)
    try {
      localStorage.setItem(storageKey, remind ? String(Date.now() + 86_400_000) : "done")
    } catch { /* The dialog still closes if the browser blocks storage. */ }
  }

  if (!offer) return null
  return (
    <Dialog label="Ask more questions each day" onClose={() => dismiss()}
      className="m-auto w-[min(92vw,27rem)] rounded-2xl p-5 shadow-xl sm:p-6">
      <div className="flex items-center justify-between">
        <KeyRound className="size-10 rounded-xl bg-aura-cobalt-soft p-2 text-aura-cobalt-hover" aria-hidden="true" />
        <Button variant="ghost" size="icon" aria-label="Dismiss key setup" title="Dismiss key setup" onClick={() => dismiss()}>
          <X aria-hidden="true" />
        </Button>
      </div>
      <h2 className="mt-4 text-xl font-semibold tracking-tight">Ask more questions each day</h2>
      <p className="mt-2 text-sm leading-relaxed text-aura-slate">
        For best results, we recommend adding <strong className="text-foreground">both Gemini and Groq API keys</strong>.
        AURA can switch providers if one reaches its limit.
      </p>
      <p className="mt-2 text-sm leading-relaxed text-aura-slate">
        Even one key raises your daily limit from{" "}
        <strong className="text-foreground">{offer.current} to {offer.next} questions</strong>.
        We’ll show you how to get each free key step by step.
      </p>
      <div className="mt-6 flex flex-col gap-2 sm:flex-row-reverse">
        <Link href="/settings/api-keys" className={buttonVariants()} onClick={() => dismiss()}>Add API keys</Link>
        <Button variant="ghost" onClick={() => dismiss(true)}>Remind me later</Button>
      </div>
    </Dialog>
  )
}
