"use client"

import { useEffect } from "react"
import { AlertTriangle } from "lucide-react"
import { useRouter } from "next/navigation"

interface ErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

/** Error boundary for the /dashboard route — required by CLAUDE.md. */
export default function DashboardError({ error, reset }: ErrorProps) {
  const router = useRouter()

  useEffect(() => {
    console.error("[dashboard] render error:", error)
  }, [error])

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#f5f8ff] px-4">
      <div className="max-w-sm rounded-2xl border border-red-200 bg-white p-8 text-center">
        <AlertTriangle className="mx-auto mb-4 size-8 text-red-600" />
        <h1 className="mb-2 text-lg font-semibold text-[#0b1b3b]">
          Dashboard failed to load
        </h1>
        <p className="mb-6 text-sm text-[#566a8f]">
          Something went wrong while loading your dashboard. This is usually a temporary issue.
        </p>
        <div className="flex flex-col gap-2 sm:flex-row sm:justify-center">
          <button
            type="button"
            onClick={reset}
            className="rounded-xl bg-[#2563eb] px-4 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90"
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => router.push("/")}
            className="rounded-xl border border-[#dce6f7] px-4 py-2 text-sm text-[#243656] transition-colors hover:bg-[#eff5ff]"
          >
            Go to chat
          </button>
        </div>
      </div>
    </div>
  )
}
