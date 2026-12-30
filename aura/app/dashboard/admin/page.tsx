import { getServerSession } from "next-auth"
import { redirect } from "next/navigation"
import { isAdminUser } from "@/lib/auth/admin"
import { authOptions } from "@/lib/auth/options"
import { navAccess } from "@/lib/workspace-nav"
import AdminBindingsClient from "../admin-client"

export const metadata = {
  title: "Admin · AURA",
  description: "AURA admin dashboard.",
}

/** The admin dashboard for people who also have a student or faculty dashboard. */
export default async function AdminDashboardPage() {
  const session = await getServerSession(authOptions)

  if (!session?.user) {
    redirect("/login")
  }
  if (!isAdminUser(session.user) || session.user.role === "admin") {
    redirect("/dashboard")
  }

  return <AdminBindingsClient secondary access={navAccess(session.user)} />
}
