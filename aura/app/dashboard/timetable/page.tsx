import { getServerSession } from "next-auth"
import { redirect } from "next/navigation"
import { authOptions } from "@/lib/auth/options"
import { WorkspaceShell } from "@/components/ui/workspace-shell"
import { CampusTimetable } from "./campus-timetable"
import sessions from "./winter.json"

export const metadata = { title: "Winter 2026–27 timetable · AURA" }

export default async function TimetablePage() {
  const session = await getServerSession(authOptions)
  if (!session?.user) redirect("/login")
  if (session.user.role === "guest") redirect("/")

  return (
    <WorkspaceShell
      section="dashboard"
      activeHref="/dashboard/timetable"
      title="Campus timetable"
      subtitle="Winter 2026–27 · Monday to Friday · All times in IST"
      showAdminLink={session.user.role !== "admin" && session.user.isAdmin}
    >
      <CampusTimetable sessions={sessions} />
    </WorkspaceShell>
  )
}
