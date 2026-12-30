import type { Metadata } from "next"
import Link from "next/link"
import { buttonVariants } from "@/components/ui/button"
import { PageMessage } from "@/components/ui/page-message"

export const metadata: Metadata = { title: "Page not found · AURA" }

export default function NotFound() {
  return (
    <PageMessage
      title="This page isn't here"
      actions={
        <>
          <Link href="/" className={buttonVariants()}>Ask AURA</Link>
          <Link href="/dashboard" className={buttonVariants({ variant: "outline" })}>Open dashboard</Link>
        </>
      }
    >
      The link may be old or mistyped. Ask AURA what you were looking for, or go back to your dashboard.
    </PageMessage>
  )
}
