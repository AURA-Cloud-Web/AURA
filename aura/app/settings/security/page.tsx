"use client"

import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { useRouter } from "next/navigation"
import { PageLoading } from "@/components/ui/page-loading"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { SignedInDevices } from "@/components/features/settings/SignedInDevices"
import { TwoFactorSettings } from "@/components/features/settings/TwoFactorSettings"

export default function SecuritySettingsPage() {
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

  // The settings below update the session, which counts as loading again. Closing the page
  // then would lose what they are showing, such as recovery codes that are shown only once.
  if ((status === "loading" && !session) || status === "unauthenticated" || isGuest) {
    return <PageLoading />
  }

  return (
    <WorkspaceShell
      section="settings"
      showAdminLink={session?.user?.isAdmin === true && session.user.role !== "admin"}
      activeHref="/settings/security"
      title="Security"
      subtitle="How and where you sign in to AURA."
      showCalendarSettings={hasCalendarSettings}
      showPulse={role === "student"}
      contentClassName="max-w-3xl space-y-5"
    >
      <TwoFactorSettings />
      <SignedInDevices />
    </WorkspaceShell>
  )
}
