"use client"

import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { Loader2, ArrowUpRight } from "lucide-react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { PrivacyPolicyContent } from "@/components/features/settings/PrivacyPolicyContent"

export default function PrivacySettingsPage() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const isGuest = session?.user?.role === "guest"
  const role = (session?.user?.role as string) || ""
  const hasCalendarSettings =
    role === "student" || role.startsWith("faculty") || role.startsWith("dean") || role === "registrar"

  useEffect(() => {
    if (status === "unauthenticated" || isGuest) {
      router.push("/login")
    }
  }, [status, isGuest, router])

  if (status === "loading" || status === "unauthenticated" || isGuest) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-aura-canvas">
        <Loader2 className="size-7 animate-spin text-aura-cobalt" />
      </div>
    )
  }

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings/privacy"
      title="Privacy & Data Sharing"
      subtitle="How AURA handles account, chat, and calendar information."
      badge="Privacy"
      showCalendarSettings={hasCalendarSettings}
      contentClassName="max-w-3xl space-y-5"
    >
      <div className="rounded-2xl border border-border bg-card p-6 shadow-2xs">
        <h2 className="text-lg font-bold text-foreground">AURA Privacy Policy</h2>
        <p className="mt-2 text-sm leading-relaxed text-aura-slate">
          This policy explains how AURA handles information you provide when using the assistant and optional Google Calendar features. Updated 21 December 2026.
        </p>
        <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2 text-sm font-medium text-aura-cobalt-hover">
          <Link href="/privacy" className="inline-flex items-center gap-1 underline">
            Public policy <ArrowUpRight className="size-4" aria-hidden />
          </Link>
          <Link href="/terms" className="inline-flex items-center gap-1 underline">
            Terms of Service <ArrowUpRight className="size-4" aria-hidden />
          </Link>
        </div>
      </div>
      <PrivacyPolicyContent />
    </WorkspaceShell>
  )
}
