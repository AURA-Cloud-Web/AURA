"use client"

import { useEffect } from "react"
import { signOut, useSession } from "next-auth/react"
import { Loader2 } from "lucide-react"

import { TwoFactorCodeForm } from "@/components/features/settings/TwoFactorCodeForm"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { postTwoFactor } from "@/lib/two-factor-client"

/** The second step of signing in, for people who turned it on in Settings. */
export default function TwoFactorPage() {
  const { data: session, status, update } = useSession()
  const pending = session?.user?.twoFactorPending === true

  // A full load, so nothing the page rendered before the code is kept.
  useEffect(() => {
    if (status !== "loading" && !pending) window.location.replace("/")
  }, [status, pending])

  const verify = async (code: string) => {
    const result = await postTwoFactor<{ ticket: string }>("/api/auth/two-factor", { code })
    if (!result.ok) return result.error
    const next = await update({ twoFactorTicket: result.body.ticket })
    return !next || next.user.twoFactorPending ? "Could not finish signing in. Please try the next code." : null
  }

  return (
    <main id="main-content" className="flex min-h-dvh flex-col items-center justify-center bg-aura-canvas px-4 py-8">
      <div className="absolute right-3 top-3 sm:right-5 sm:top-5"><ThemeToggle /></div>
      <div className="w-full max-w-[24rem] space-y-6">
        <div className="text-center">
          <BrandMark className="mx-auto size-12" />
          <h1 className="mt-4 text-xl font-semibold tracking-tight text-aura-navy">Enter your code</h1>
          <p className="mt-1 text-sm text-aura-slate">
            {pending ? `One more step to sign in as ${session.user.email}.` : "One more step to sign in."}
          </p>
        </div>
        <div className="rounded-2xl border border-border bg-card p-6 shadow-sm">
          {pending ? (
            <TwoFactorCodeForm action="Continue" autoFocus onSubmit={verify} />
          ) : (
            <div role="status" className="grid h-32 place-items-center">
              <Loader2 className="size-6 animate-spin text-aura-cobalt" />
              <span className="sr-only">Opening AURA…</span>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => void signOut({ callbackUrl: "/login" })}
          className="w-full text-center text-sm text-aura-slate hover:text-aura-navy hover:underline"
        >
          Sign out
        </button>
      </div>
    </main>
  )
}
