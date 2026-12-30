"use client"

import { useEffect } from "react"
import { Button, buttonVariants } from "@/components/ui/button"
import { PageMessage } from "@/components/ui/page-message"

/** Shown in place of a page that failed to render. */
export default function PageError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    window.reportError(error)
  }, [error])

  return (
    <PageMessage
      title="This page didn't load"
      actions={
        <>
          <Button onClick={() => retry()}>Try again</Button>
          {/* A full load, in case the page's own code is what failed. */}
          {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
          <a href="/" className={buttonVariants({ variant: "outline" })}>Back to chat</a>
        </>
      }
    >
      Something went wrong on our side, and the team has been told. Your chats are safe.
    </PageMessage>
  )
}
