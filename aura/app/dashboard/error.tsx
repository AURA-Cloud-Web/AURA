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
    <div className="flex min-h-screen items-center justify-center bg-aura-canvas px-4">
      <div className="max-w-sm rounded-2xl border border-red-200 bg-card p-8 text-center">
        <AlertTriangle className="mx-auto mb-4 size-8 text-destructive" />
        <h1 className="mb-2 text-lg font-semibold text-foreground">
          Dashboard failed to load
        </h1>
        <p className="mb-6 text-sm text-aura-slate">
          Something went wrong while loading your dashboard. This is usually a temporary issue.
        </p>
        <div className="flex flex-col gap-2 sm:flex-row sm:justify-center">
          <button
            type="button"
            onClick={reset}
            className="rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground transition-opacity hover:opacity-90"
          >
            Try again
          </button>
          <button
            type="button"
            onClick={() => router.push("/")}
            className="rounded-xl border border-border px-4 py-2 text-sm text-aura-navy-soft transition-colors hover:bg-aura-surface-muted"
          >
            Go to chat
          </button>
        </div>
      </div>
    </div>
  )
}
