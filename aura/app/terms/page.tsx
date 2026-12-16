import type { Metadata } from "next"
import Link from "next/link"
import { BrandMark } from "@/components/ui/brand-mark"
import { ThemeToggle } from "@/components/ui/theme-toggle"
import { ArrowLeft } from "lucide-react"

export const metadata: Metadata = {
  title: "Terms of Service · AURA",
  description:
    "Terms of Service governing access to AURA, the AI campus assistant for Dhirubhai Ambani University (DAU).",
}

export default function TermsOfServicePage() {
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
            <Link href="/privacy" className="font-medium text-aura-cobalt-hover underline">
              Privacy Policy
            </Link>
            <time dateTime="2026-12-13" className="text-aura-slate">Updated 13 December 2026</time>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-accent px-3 py-1 text-xs font-semibold text-aura-cobalt-hover">
            <BrandMark className="size-5" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
            Terms of Service
          </h1>
          <p className="text-sm leading-relaxed text-aura-slate sm:text-base">
            By accessing or using AURA (<span className="font-medium text-foreground">aura-dau-web.vercel.app</span>),
            you agree to these Terms of Service and our{" "}
            <Link href="/privacy" className="font-medium text-aura-cobalt-hover underline">
              Privacy Policy
            </Link>
            .
          </p>
        </header>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            1. Eligibility &amp; Accounts
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            Personalized AURA features (timetables, study goals, office-hour bookings,
            and Google Calendar sync) require an authorized{" "}
            <code className="rounded bg-aura-surface-muted px-1.5 py-0.5 text-aura-cobalt-hover">@dau.ac.in</code> Google Workspace account.
            Guest mode is provided for general public inquiries about university programmes,
            admissions, and campus life. You are responsible for activity performed under
            your signed-in session.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            2. Acceptable Use
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-aura-navy-soft">
            <li>
              Use AURA only for lawful academic, scheduling, and campus-information
              purposes.
            </li>
            <li>
              Do not attempt to bypass authentication, probe internal APIs, enumerate other
              users&apos; private schedules, spam booking requests, or circumvent rate
              limits.
            </li>
            <li>
              Moderated community content (such as Campus Pulse reviews) must remain
              respectful and accurate; administrators may hide or remove abusive content.
            </li>
          </ul>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            3. AI Responses &amp; Official University Information
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            AURA answers questions using grounded university documents and displays
            citations when available. However, AI-generated summaries may occasionally be
            incomplete or outdated; always verify critical academic regulations,
            examination schedules, and fee deadlines against official DAU circulars and
            academic office notices.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            4. Google Calendar Integration
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            If you connect your Google Calendar, you authorize AURA to read availability or
            manage AURA-created timetable, study-goal, and confirmed booking events solely
            at your direction. You can disconnect your calendar and revoke access at any
            time in Settings.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-border bg-card p-6 shadow-xs">
          <h2 className="text-lg font-bold text-foreground">
            5. Availability, Changes &amp; Contact
          </h2>
          <p className="text-sm leading-relaxed text-aura-navy-soft">
            AURA is provided on an &ldquo;as is&rdquo; and &ldquo;as available&rdquo; basis
            and may be updated, rate-limited, or temporarily unavailable during maintenance.
            Questions or issues regarding these terms can be sent to{" "}
            <a
              href="mailto:aura-admin@dau.ac.in"
              className="font-semibold text-aura-cobalt-hover underline"
            >
              aura-admin@dau.ac.in
            </a>
            .
          </p>
        </section>
      </main>
    </div>
  )
}
