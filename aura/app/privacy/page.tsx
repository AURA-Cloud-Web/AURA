import type { Metadata } from "next"
import Link from "next/link"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { ArrowLeft } from "lucide-react"
import { PrivacyPolicyContent } from "@/components/features/settings/PrivacyPolicyContent"

export const metadata: Metadata = {
  title: "Privacy Policy · AURA",
  description:
    "How AURA (Dhirubhai Ambani University AI Assistant) collects, uses, protects, and deletes account and Google Calendar data.",
}

export default function PrivacyPolicyPage() {
  return (
    <div className="min-h-screen bg-aura-canvas px-4 py-10 text-foreground sm:px-6 lg:px-8">
      <main id="main-content" className="mx-auto w-full max-w-3xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <Link
              href="/login"
              className="inline-flex items-center gap-2 rounded-xl border border-border bg-card px-4 py-2 text-xs font-semibold text-aura-navy-soft shadow-2xs transition-colors hover:border-aura-border-strong hover:text-aura-cobalt-hover"
            >
              <ArrowLeft className="size-3.5" /> Back to AURA
            </Link>
          </div>
          <div className="flex items-center gap-4 text-xs text-aura-slate">
            <Link href="/terms" className="font-medium text-aura-cobalt-hover underline">
              Terms of Service
            </Link>
            <time dateTime="2026-12-21" className="text-aura-slate">Updated 21 December 2026</time>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-accent px-3 py-1 text-xs font-semibold text-aura-cobalt-hover">
            <BrandMark className="size-5" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
            Privacy Policy
          </h1>
          <p className="text-sm leading-relaxed text-aura-slate sm:text-base">
            This Privacy Policy explains how AURA collects, uses, stores, and protects
            information when you use the AURA web application at{" "}
            <span className="font-medium text-foreground">aura-dau-web.vercel.app</span>, including
            optional Google Calendar integration.
          </p>
        </header>

        <PrivacyPolicyContent />
      </main>
    </div>
  )
}
