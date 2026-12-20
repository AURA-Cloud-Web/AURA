"use client"

import { useEffect } from "react"
import { useSession } from "next-auth/react"
import { Loader2, Clock } from "lucide-react"
import { useRouter } from "next/navigation"
import { WorkspaceShell } from "@/components/ui/workspace-shell"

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
      subtitle="Faculty sharing options and availability."
      badge="Privacy"
      showCalendarSettings={hasCalendarSettings}
      contentClassName="max-w-3xl"
    >
      <div className="rounded-2xl border border-border bg-card p-6 shadow-2xs">
        <div className="flex items-start gap-3.5">
          <div className="mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-xl bg-accent text-aura-cobalt ring-1 ring-blue-200/80">
            <Clock className="size-5" aria-hidden />
          </div>
          <div>
            <h2 className="text-base font-bold text-foreground">Coming soon</h2>
            <p className="mt-1.5 text-sm leading-relaxed text-aura-slate">
              Faculty access controls are not available yet. You can’t grant or change access from this page.
            </p>
          </div>
        </div>
      </div>
    </WorkspaceShell>
  )
}
