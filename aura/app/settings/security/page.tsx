"use client"

import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { Loader2 } from "lucide-react"
import { useRouter } from "next/navigation"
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
      activeHref="/settings/security"
      title="Security"
      subtitle="How and where you sign in to AURA."
      badge="Security"
      showCalendarSettings={hasCalendarSettings}
      contentClassName="max-w-3xl space-y-5"
    >
      <TwoFactorSettings />
      <SignedInDevices />
    </WorkspaceShell>
  )
}
