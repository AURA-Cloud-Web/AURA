"use client"

import React from "react"
import { useRouter } from "next/navigation"
import { FacultyCalendarDashboard } from "@/components/features/dashboard/FacultyCalendarDashboard"
import { InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import AdminBindingsClient from "./admin-client"

interface DashboardShellProps {
  user: {
    role: "student" | "faculty" | "admin" | "guest"
    isAdmin?: boolean
    name?: string | null
    email?: string | null
    department?: string
    erpId: string
    currentYear?: number
    currentSem?: number
    currentSec?: string
  }
}

export default function DashboardShell({ user }: DashboardShellProps) {
  const router = useRouter()

  const handleSelectPrompt = (text: string) => {
    router.push(`/?prompt=${encodeURIComponent(text)}`)
  }

  const role = (user.role as string) || ""
  const userName = user.name || "User"
  const departmentName = user.department

  let body: React.ReactNode

  if (role.startsWith("faculty") || role.startsWith("dean") || role === "registrar") {
    body = (
      <FacultyCalendarDashboard
        userName={userName}
        departmentName={departmentName}
        isAdmin={user.isAdmin}
        onSelectPrompt={handleSelectPrompt}
      />
    )
  } else if (role === "admin") {
    body = <AdminBindingsClient />
  } else {
    body = (
      <div className="flex h-[100dvh] items-center justify-center bg-aura-canvas font-sans text-foreground">
        <p className="text-sm text-aura-slate">Unauthorized role access: {role}</p>
      </div>
    )
  }

  return (
    <>
      {body}
      <InstallPromptBanner />
    </>
  )
}
