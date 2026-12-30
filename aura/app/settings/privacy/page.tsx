"use client"

import { useEffect } from "react"
import { useSession } from "next-auth/react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { PageLoading } from "@/components/ui/page-loading"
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
    return <PageLoading />
  }

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings/privacy"
      title="Privacy"
      subtitle="How AURA handles account, chat, and calendar information."
      showCalendarSettings={hasCalendarSettings}
      showPulse={role === "student"}
      contentClassName="max-w-3xl space-y-8"
    >
      <p className="max-w-prose text-pretty text-base leading-relaxed text-aura-slate">
        What AURA keeps when you use the assistant and Google Calendar, and how to delete it. Updated 21 December 2026. See
        also the <Link href="/privacy" className="font-medium text-aura-cobalt-hover underline underline-offset-2">public policy</Link>{" "}
        and the <Link href="/terms" className="font-medium text-aura-cobalt-hover underline underline-offset-2">Terms of Service</Link>.
      </p>
      <PrivacyPolicyContent />
    </WorkspaceShell>
  )
}
