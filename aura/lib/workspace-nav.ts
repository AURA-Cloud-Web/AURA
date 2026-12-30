import { Headset, LayoutDashboard, Megaphone, MessageSquare, Settings, ShieldCheck, type LucideIcon } from "lucide-react"

/** Which of the optional places someone can open. */
export interface NavAccess {
  /** The booking assistant and calendar settings, which only students and faculty can use. */
  showCalendarSettings: boolean
  /** Campus Pulse is for students only. */
  showPulse: boolean
  /** Link to /dashboard/admin, for people whose own dashboard is not the admin one. */
  showAdminLink: boolean
}

export interface NavItem {
  href: string
  label: string
  /** Shorter name for the narrow bar on phones. */
  short: string
  icon: LucideIcon
  active: boolean
}

export function navAccess(user: { role?: string | null; isAdmin?: boolean } | null | undefined): NavAccess {
  const role = user?.role ?? ""
  return {
    showCalendarSettings: role === "student" || role.startsWith("faculty") || role.startsWith("dean") || role === "registrar",
    showPulse: role === "student",
    showAdminLink: user?.isAdmin === true && role !== "admin",
  }
}

export function navItems(pathname: string, { showCalendarSettings, showPulse, showAdminLink }: NavAccess): NavItem[] {
  const item = (href: string, label: string, short: string, icon: LucideIcon, active = pathname === href) => ({ href, label, short, icon, active })
  return [
    item("/", "AI assistant", "Chat", MessageSquare),
    item("/dashboard", "Dashboard", "Dashboard", LayoutDashboard),
    ...(showPulse ? [item("/pulse", "Campus Pulse", "Pulse", Megaphone)] : []),
    ...(showCalendarSettings ? [item("/book", "Booking assistant", "Book", Headset)] : []),
    ...(showAdminLink ? [item("/dashboard/admin", "Admin", "Admin", ShieldCheck)] : []),
    item("/settings", "Settings", "Settings", Settings, pathname.startsWith("/settings")),
  ]
}
