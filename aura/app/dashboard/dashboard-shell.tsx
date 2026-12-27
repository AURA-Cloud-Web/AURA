"use client"

import React from "react"
import dynamic from "next/dynamic"
import { useRouter } from "next/navigation"
import { DashboardSkeleton } from "@/components/features/dashboard/DashboardSkeleton"
import { InstallPromptBanner } from "@/components/features/chat-ui/InstallPromptBanner"
import { chatStorageScope } from "@/lib/auth/chat-storage"

// One dashboard for each role, so nobody downloads the other two.
const loading = () => <DashboardSkeleton />
const StudentAcademicDashboard = dynamic(() => import("@/components/features/dashboard/StudentAcademicDashboard").then(m => m.StudentAcademicDashboard), { loading })
const FacultyCalendarDashboard = dynamic(() => import("@/components/features/dashboard/FacultyCalendarDashboard").then(m => m.FacultyCalendarDashboard), { loading })
const AdminBindingsClient = dynamic(() => import("./admin-client"), { loading })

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

  if (role === "student") {
    // Shows its own install banner.
    return (
      <StudentAcademicDashboard
        userName={user.name || "Student"}
        departmentName={departmentName}
        storageScope={chatStorageScope(user)}
        isAdmin={user.isAdmin}
      />
    )
  }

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
