"use client"

import { useEffect } from "react"
import { useRouter } from "next/navigation"
import { Button } from "@/components/ui/button"
import { PageMessage } from "@/components/ui/page-message"

interface ErrorProps {
  error: Error & { digest?: string }
  reset: () => void
}

/** Error boundary for the /dashboard route. */
export default function DashboardError({ error, reset }: ErrorProps) {
  const router = useRouter()

  useEffect(() => {
    window.reportError(error)
  }, [error])

  return (
    <PageMessage
      title="Your dashboard didn't load"
      actions={
        <>
          <Button onClick={reset}>Try again</Button>
          <Button variant="outline" onClick={() => router.push("/")}>Go to chat</Button>
        </>
      }
    >
      This usually passes in a moment. Your classes and meetings are safe.
    </PageMessage>
  )
}
