import { getServerSession } from "next-auth"
import { redirect } from "next/navigation"
import { authOptions } from "@/lib/auth/options"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { signSessionInternalJwt } from "@/lib/auth/internal-jwt"
import { backendUrl, BACKEND_TIMEOUT_MS } from "@/lib/api/backend"
import { CampusTimetable, type CampusSchedule } from "./campus-timetable"

export const metadata = { title: "Winter 2026–27 timetable · AURA" }

async function readSchedule(token: string): Promise<CampusSchedule | null> {
  try {
    const response = await fetch(backendUrl("/timetable/campus"), {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: AbortSignal.timeout(BACKEND_TIMEOUT_MS),
    })
    if (!response.ok) return null
    const data = await response.json()
    return Array.isArray(data?.sessions) && Array.isArray(data?.notes) ? data : null
  } catch {
    return null
  }
}

export default async function TimetablePage() {
  const session = await getServerSession(authOptions)
  if (!session?.user) redirect("/login")
  if (session.user.role === "guest") redirect("/")

  const token = signSessionInternalJwt(session.user)
  const schedule = token ? await readSchedule(token) : null
  return (
    <WorkspaceShell
      section="dashboard"
      activeHref="/dashboard/timetable"
      title="Campus timetable"
      subtitle="Winter 2026–27 · Monday to Friday · All times in IST"
      showAdminLink={session.user.role !== "admin" && session.user.isAdmin}
    >
      {schedule ? <CampusTimetable {...schedule} /> : (
        <div role="alert" className="rounded-xl border border-border bg-card p-5">
          The campus timetable is temporarily unavailable. Refresh the page to try again.
        </div>
      )}
    </WorkspaceShell>
  )
}
