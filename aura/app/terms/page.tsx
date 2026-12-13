import type { Metadata } from "next"
import Link from "next/link"
import { ArrowLeft, FileText } from "lucide-react"

export const metadata: Metadata = {
  title: "Terms of Service · AURA",
  description:
    "Terms of Service governing access to AURA, the AI campus assistant for Dhirubhai Ambani University (DAU).",
}

export default function TermsOfServicePage() {
  return (
    <div className="relative min-h-screen bg-theme-black px-4 py-10 text-neutral-100 sm:px-6 lg:px-8">
      <div className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute inset-0 bg-[linear-gradient(to_right,rgba(255,255,255,0.025)_1px,transparent_1px),linear-gradient(to_bottom,rgba(255,255,255,0.025)_1px,transparent_1px)] bg-[size:24px_24px]" />
        <div className="absolute -left-32 -top-32 size-96 rounded-full bg-theme-red/10 blur-3xl" />
        <div className="absolute -bottom-32 -right-32 size-96 rounded-full bg-theme-yellow/10 blur-3xl" />
      </div>

      <main
        id="main-content"
        className="relative z-10 mx-auto w-full max-w-3xl space-y-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link
            href="/login"
            className="inline-flex items-center gap-2 rounded-xl border border-theme-gray-light bg-theme-gray px-4 py-2 text-xs font-semibold text-neutral-300 transition-colors hover:text-white"
          >
            <ArrowLeft className="size-3.5" /> Back to AURA
          </Link>
          <div className="flex items-center gap-4 text-xs text-neutral-400">
            <Link href="/privacy" className="underline hover:text-white">
              Privacy Policy
            </Link>
            <span className="font-mono text-neutral-500">LAST UPDATED: 2026-12-13</span>
          </div>
        </div>

        <header className="space-y-3">
          <div className="inline-flex items-center gap-2 rounded-full border border-theme-gray-light bg-theme-gray/80 px-3 py-1 text-xs text-neutral-300">
            <FileText className="size-3.5 text-theme-yellow" />
            AURA · Dhirubhai Ambani University (DAU)
          </div>
          <h1 className="text-3xl font-black tracking-tight text-neutral-100 sm:text-4xl">
            Terms of Service
          </h1>
          <p className="text-sm leading-relaxed text-neutral-400 sm:text-base">
            By accessing or using AURA (<span className="text-neutral-200">aura-dau-web.vercel.app</span>),
            you agree to these Terms of Service and our{" "}
            <Link href="/privacy" className="text-theme-yellow underline">
              Privacy Policy
            </Link>
            .
          </p>
        </header>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            1. Eligibility &amp; Accounts
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            Personalized AURA features (timetables, study goals, office-hour bookings,
            and Google Calendar sync) require an authorized{" "}
            <code className="text-theme-yellow">@dau.ac.in</code> Google Workspace account.
            Guest mode is provided for general public inquiries about university programmes,
            admissions, and campus life. You are responsible for activity performed under
            your signed-in session.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            2. Acceptable Use
          </h2>
          <ul className="list-disc space-y-2 pl-5 text-sm leading-relaxed text-neutral-300">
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

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            3. AI Responses &amp; Official University Information
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            AURA answers questions using grounded university documents and displays
            citations when available. However, AI-generated summaries may occasionally be
            incomplete or outdated; always verify critical academic regulations,
            examination schedules, and fee deadlines against official DAU circulars and
            academic office notices.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            4. Google Calendar Integration
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            If you connect your Google Calendar, you authorize AURA to read availability or
            manage AURA-created timetable, study-goal, and confirmed booking events solely
            at your direction. You can disconnect your calendar and revoke access at any
            time in Settings.
          </p>
        </section>

        <section className="space-y-3 rounded-2xl border border-theme-gray-light bg-theme-gray/60 p-6 backdrop-blur-xl">
          <h2 className="text-lg font-bold text-neutral-100">
            5. Availability, Changes &amp; Contact
          </h2>
          <p className="text-sm leading-relaxed text-neutral-300">
            AURA is provided on an &ldquo;as is&rdquo; and &ldquo;as available&rdquo; basis
            and may be updated, rate-limited, or temporarily unavailable during maintenance.
            Questions or issues regarding these terms can be sent to{" "}
            <a
              href="mailto:aura-admin@dau.ac.in"
              className="font-medium text-theme-yellow underline"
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
