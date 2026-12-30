"use client"

import { useEffect } from "react"
import { Button } from "@/components/ui/button"
import { PageMessage } from "@/components/ui/page-message"

export default function PrivacyError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    window.reportError(error)
  }, [error])

  return (
    <PageMessage title="The privacy page didn't load" actions={<Button onClick={reset}>Try again</Button>}>
      Something went wrong on our side, and the team has been told.
    </PageMessage>
  )
}
